"""Small source-backed navigation samples, separate from fresh-home contracts."""

import re

from arcgen import requirements, seeds


def journey(scenario):
    """View one ordered Given/When/Then without merging distinct source steps."""
    clauses = {}
    for raw in scenario.get('steps') or []:
        step = requirements.unambiguous_step(raw)
        if not step or step.keys() - {'id', 'references', 'given', 'when', 'then'}:
            return {}
        # Keys in one mapping describe one step. Across mappings order matters.
        parts = [(key, step[key]) for key in ('given', 'when', 'then') if key in step]
        if not parts:
            return {}
        for key, text in parts:
            if key in clauses or not isinstance(text, str) or not text.strip():
                return {}
            clauses[key] = text
    if list(clauses) not in (['when', 'then'], ['given', 'when', 'then']):
        return {}
    return clauses


_QUOTE = r'(?:"[^"\n]{1,64}"|“[^”\n]{1,64}”|`[^`\n]{1,64}`)'
_ACTOR = re.compile(r'^(?:the ([\w-]+) )?(?:(signs?|logs?) in(?:, (?:and )?| and ))?', re.I)
_OPEN = re.compile(rf'opens? (?:the )?(?P<target>{_QUOTE}|[\w-]+(?: [\w-]+){{0,4}}?)'
                   r'(?: page)?(?= and |[.,;]|$)', re.I)
_ENTRY = re.compile(rf'\bhas (?:an? |the )(?:valid )?({_QUOTE}) entry\b', re.I)
_RECORD = re.compile(rf'opens? (?:the )?(?:(?:visible|seeded|existing) )?(?:({_QUOTE}) )?'
                     r'([\w-]+(?: [\w-]+){0,2}) entry(?= and |[.,;]|$)', re.I)
_REOPEN = re.compile(
    rf're-?opens? (?:the )?(?:same )?({_QUOTE}|[\w-]+(?: [\w-]+){{0,4}}?)(?= and |[.,;]|$)', re.I)
_UNCERTAIN = re.compile(r"\b(?:not|never|denied|without access|example|unless|if|might|may|or)\b|n't\b|\?", re.I)
_NEGATIVE = re.compile(r'\b(?:absent|no|hidden|redirected|missing|unavailable|unauthorized|forbidden|'
                       r'refused|blocked|restricted|error|cannot|unable|fails?)\b', re.I)
_DESTINATION = re.compile(r'(?:open|view|visit)s? (?:the )?([^.,;!?]{1,130})[.!]?$', re.I)
_WRITE = re.compile(r'\b(?:create|save|delete|submit|update|confirm|edit|remove|send|publish|post|'
                    r'upload|rename|archive|move|change|close|merge|add|apply)s?\b', re.I)


def _action(text):
    # Preserve literal whitespace when comparing the source's own spellings.
    return re.sub(rf'{_QUOTE}|\s+', lambda m: ' ' if m[0].isspace() else m[0],
                  requirements.ui_passage(text)).strip()


def opening_scope(scenario):
    """Keep paths through different parents even if the final title is shared."""
    parts = journey(scenario)
    given, known = seeds.prose_view(parts.get('given', ''))
    return (given.strip() if known else ''), _action(parts.get('when', ''))


def direct_destination(scenario, *, independent_detail=False):
    """Choose only a navigation-ending candidate. The author must confirm its applicability."""
    if not (parts := journey(scenario)):
        return
    outcome = re.sub(_QUOTE, 'item', requirements.ui_passage(parts['then']))
    if independent_detail:
        # A later choice of secondary content does not make an earlier,
        # mandatory identity check optional. Keep the full Then for the author.
        if (_NEGATIVE.search(outcome) or any(m[0].lower() != 'or' for m in _UNCERTAIN.finditer(outcome))
                or re.search(r'\b(?:except|instead|otherwise|only if|when)\b', outcome, re.I)):
            return
        outcome = re.split(r',\s+and\s+', outcome, maxsplit=1, flags=re.I)[0]
        if not re.fullmatch(r'(?:[\w-]+\s+){0,5}detail(?: page| view)?\s+'
                            r'(?:displays|shows|contains|has)\s+[^;.!?]{0,120}\bheading\b[^;.!?]*[.!]?',
                            outcome.strip(), re.I):
            return
    if (_UNCERTAIN.search(outcome) or _NEGATIVE.search(outcome)
            or not re.search(r'\b(?:heading|detail page|page title)\b', outcome, re.I)):
        return
    action = _action(parts['when'])
    masked = re.sub(_QUOTE, lambda m: 'x' * len(m[0]), action)
    if _UNCERTAIN.search(masked) or _NEGATIVE.search(masked) or re.search(r'[`"“”]', masked):
        return
    actor = _ACTOR.match(masked)
    if independent_detail and (_WRITE.search(masked[actor.end():])
                               or re.search(r'\b(?:new|then|and)\b', masked[actor.end():], re.I)):
        return
    # Avoid treating a subsequent edit as part of the name. Bare clicks are
    # ambiguous. Keep them only as intermediate steps before the final open.
    start = actor.end()
    for separator in re.finditer(r', (?:and |then )?| (?:and |then )', masked):
        if separator.start() < start:
            continue
        segment = masked[start:separator.start()]
        if not re.fullmatch(r'(?:open|visit|view|follow|click)s? [\w -]{1,100}', segment, re.I):
            return
        if segment.lower().startswith('click') and _WRITE.search(action[start:separator.start()]):
            return
        start = separator.end()
    target = _DESTINATION.fullmatch(masked, start)
    if target:
        return action[target.start(1):target.end(1)].strip(), bool(actor[2])


def _label(target):
    return target[1:-1] if re.fullmatch(_QUOTE, target) else target


_FIRST_TITLE = re.compile(
    rf'opens? (?:the )?(?:(?P<kind>visible|existing|seeded) )?(?P<title>{_QUOTE})'
    r'(?: [\w-]+){0,3}?(?= and | then |[,.!;]|$)', re.I)
_HEADING = re.compile(rf'({_QUOTE}) heading\b|\bheading (?:is |reads )(?:exactly )?({_QUOTE})', re.I)


def arrival_titles(tree, *, visible_in=None):
    """Sample explicit first openings with a matching title assertion, without inventing a link."""
    result = {}
    for node in tree.nodes.values():
        if visible_in is not None and node.id not in visible_in:
            continue
        for scenario in node.scenarios:
            sid = scenario.get('id')
            parts = journey(scenario)
            if not sid or not parts:
                continue
            refs = [requirements.unambiguous_step(s).get('references', []) for s in scenario['steps']]
            if any(not isinstance(r, list) or not all(isinstance(v, str) and v.strip() for v in r) for r in refs):
                continue
            when = _action(parts['when'])
            action = when[_ACTOR.match(when).end():]
            opened = _FIRST_TITLE.match(action)
            if not opened or (visible_in is not None and (opened['kind'] or '').lower() != 'visible'):
                continue
            title = _label(opened['title'])
            if not title or title != ' '.join(title.split()):
                continue
            # Only a positive heading in the first outcome clause. No label
            # extraction from setup data, later edits, or optional alternatives.
            outcome = _action(parts['then'])
            masked = re.sub(_QUOTE, lambda m: 'x' * len(m[0]), outcome)
            stop = re.search(r'[,;.!?](?:\s|$)', masked)
            end = stop.start() if stop else len(masked)
            match = _HEADING.search(outcome[:end])
            if not match or _label(match[1] or match[2]) != title:
                continue
            # A choice of secondary content after ", and" need not make
            # the preceding heading optional. Retain all other qualifiers.
            mandatory = re.split(r',\s+and\s+', masked, maxsplit=1, flags=re.I)[0]
            if (_UNCERTAIN.search(mandatory)
                    or any(m[0].lower() != 'or' for m in _UNCERTAIN.finditer(masked))
                    or re.search(r'\b(?:instead|otherwise|except|when|optional)\b', masked, re.I)):
                continue
            action = re.sub(_QUOTE, 'title', action)
            if _UNCERTAIN.search(action) or any(_NEGATIVE.search(t) or re.search(r'[`"“”]', t)
                                               for t in (masked, action)):
                continue
            result[sid] = title
            if len(result) == 12:
                return result
    return result


def arrival_note(sample):
    """UI observations are independent of source coverage, permission and scoring."""
    if not isinstance(sample, dict):
        return ''
    first, links = sample.get('first'), sample.get('priorLinks')
    if (first not in ('target', 'link', 'search', 'other') or type(links) is not int or not 0 <= links <= 4
            or not all(type(sample.get(k)) is bool for k in ('startRoot', 'clickRoot', 'search'))):
        return ''
    start = '/' if sample['startRoot'] else 'another URL'
    click = '/' if sample['clickRoot'] else 'another URL'
    kind = {'target': 'the title link', 'link': 'another link', 'search': 'a searchbox fill', 'other': 'another action'}[first]
    path = f"First observed control action on {start} was {kind}. "
    hints = sample.get('hints')
    if sample['startRoot'] and type(hints) is int and 0 <= hints <= 2:
        path += f"The sample on / had {hints}{'+' if hints == 2 else ''} matching link name hints. "
    if sample['search'] and first != 'search':
        path += 'A searchbox was filled. '
    if links:
        path += f"Observed {links}{'+' if links == 4 else ''} earlier link click{'s' if links > 1 else ''}. "
    path += (f"Title link clicked on {click}, then URL changed and the matching heading was visible. "
             "Check owner separately for duplicate titles.")
    if not sample['clickRoot']:
        path += (" A sample cannot prove absence. Preserve required search and parent paths. "
                 "Check a shorter entry only where listing is allowed.")
    return path


def _initial_openings(tree):
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            parts = journey(scenario)
            if not parts.get('given') or not scenario.get('id'):
                continue
            action = _action(parts['when'])
            start = _ACTOR.match(action).end()
            if not re.match(r'opens? ', action[start:], re.I) or _UNCERTAIN.search(action):
                continue
            given, known = seeds.prose_view(parts['given'])
            if not known:
                continue
            clauses = []
            for clause in re.split(r'(?<=[.;!?])\s+', requirements.ui_passage(given)):
                if not _UNCERTAIN.search(clause) and '{' not in clause and '}' not in clause:
                    clauses.append(clause)
            yield scenario['id'], action[start:], clauses, parts['then']


def named_entries(tree):
    """The same quoted entry declared in Given and opened first by that scenario."""
    result = {}
    for sid, action, clauses, _ in _initial_openings(tree):
        opened = _OPEN.match(action)
        if not opened or not re.fullmatch(_QUOTE, opened['target']):
            continue
        label = _label(opened['target'])
        if label.strip() == label and any(
                _label(m[1]) == label and not re.search(r'\bno\b', clause[:m.start()], re.I)
                for clause in clauses for m in _ENTRY.finditer(clause)):
            result[sid] = label
    return result


def record_entries(tree):
    """A visible record to open, without inferring a label, route or listing right."""
    result = []
    for sid, action, clauses, outcome in _initial_openings(tree):
        opened = _RECORD.match(action)
        if (not opened or _NEGATIVE.search(action) or _UNCERTAIN.search(outcome)
                or _NEGATIVE.search(outcome) or _WRITE.search(opened[2])):
            continue
        title, kind = opened.groups()
        for clause in clauses:
            if _NEGATIVE.search(clause):
                continue
            if title:
                supported = any(_label(m[0]) == _label(title) and re.search(
                    r'\b' + re.escape(kind) + r'(?: named| titled)?\s+$', clause[:m.start()], re.I)
                    for m in re.finditer(_QUOTE, clause))
            else:
                supported = re.search(r'\b(?:accessible|visible|existing) ' + re.escape(kind)
                                      + r' entry\b', re.sub(_QUOTE, ' ', clause), re.I)
            if supported:
                result.append(sid)
                break
    return result


def frequent_returns(tree, routes, returns, home_transition):
    """Match wording only within one requirement and the same stated actor and login prefix."""
    openings, reopened = {}, {}
    for node in tree.nodes.values():
        if not node.scenarios:
            continue
        if not any(r in routes for r in tree.lineage(node.id)):
            continue
        for scenario in node.scenarios:
            sid = scenario.get('id')
            parts = journey(scenario)
            if not parts or not sid:
                continue
            action = _action(parts['when'])
            if _UNCERTAIN.search(action) or re.search(r'\bno\b', action, re.I):
                continue
            actor = _ACTOR.match(action)
            scope = (node.id, actor[1], bool(actor[2]))
            if match := _OPEN.match(action, actor.end()):
                key = scope, _label(match['target'])
                openings.setdefault(key, []).append(sid)
            if sid in returns:
                masked = re.sub(_QUOTE, lambda m: 'x' * len(m[0]), action)
                home = home_transition.search(masked)
                if home and (target := _REOPEN.match(action, home.start('reopen'))):
                    reopened.setdefault((scope, _label(target[1])), sid)
    samples = []
    for key, sid in reopened.items():
        ids = openings.get(key, [])
        if len(ids) >= 2 and key[1] and (other := next((i for i in ids if i != sid), None)):
            samples.append((key[1], other, sid))
    return samples[:3]
