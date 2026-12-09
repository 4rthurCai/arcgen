"""Immutable UI wording derived from requirements; preserve separate declarations and explicit owners."""

import json
import re

from arcgen import contract, requirements

QUOTED = re.compile(r'["“]([^"”\n]{2,80})["”]')
APP_PATH = 'frontend/src/lib/source-copy.ts'
CONTAINERS = {'navigation', 'menu', 'region', 'dialog', 'group', 'form', 'listbox', 'toolbar', 'banner'}
CONTAINS = re.compile(r'^\s+(?:contains?|exposes?|includes?|offers?|has)\s+(?:(?:the|a|an|links?|buttons?|controls?|options?)\s*[:,]?\s*)*$', re.I)
NEXT = re.compile(r'^\s*(?:,\s*(?:and\s+)?|and\s+)$', re.I)


# Named landmarks described in prose, with a common role explicitly supplied for every entry in the list.
LANDMARK_LIST = re.compile(r'(?:^|[.;]\s+)(?:The )?(?:"([^"\n]+)"|([A-Z][\w -]{0,60}?)) is a '
    r'(navigation|menu|toolbar|dialog|group|region)(?: landmark)? (?:exposing|containing|offering) '
    r'([^.;:\n]{1,240}?) (links|buttons|tabs|options)(?=[.;\n]|$)')
NAMED_CHILD = re.compile(r'"([^"\n]+)" (navigation|menu|toolbar|dialog|group|region) '
    r'(?:contains|includes|offers) (?:a|an) (group|region|listbox|button|link) named "([^"\n]+)"')


def literal_prose(text):
    """JSON object members are data, not independently declared UI literals.

    This applies only to the unannotated quoted-text fallback. Explicit role/name
    declarations, plain string lists and prose after an object remain available.
    Encoded JSON string examples have escaped member quotes, not this opening.
    """
    decoder = json.JSONDecoder()
    parts, end = [], 0
    for token in re.finditer(r'\{[ \t\r\n]*"', text):
        if token.start() < end:
            continue
        try:
            _, stop = decoder.raw_decode(text, token.start())
        except (ValueError, RecursionError):
            continue
        parts.extend((text[end:token.start()], ' '))
        end = stop
    parts.append(text[end:])
    return ''.join(parts)


def prose_bindings(passage):
    for m in LANDMARK_LIST.finditer(passage):
        names = [n.strip('"') for n in re.split(r', and |, | and ', m[4])]
        if all(re.fullmatch(r"[A-Z][\w' -]*", n) for n in names):
            for name in names:
                yield (m[1] or m[2], m[3]), (name, m[5][:-1])
    for parent, parent_role, role, name in NAMED_CHILD.findall(passage):
        yield (parent, parent_role), (name, role)


def catalog(tree):
    """Stable IDs for static pairs, marked-up containment clauses and punctuation-sensitive literals."""
    entries = {cid: {k: p[k] for k in ('requirement', 'name', 'role')}
        for cid, p in contract.index(tree).items() if '{' not in p['name'] and '<' not in p['name']}
    by_pair = {(p['requirement'], p['name'], p['role']): cid for cid, p in entries.items()}
    scopes = {}
    for rid, node in tree.nodes.items():
        count = 0
        for passage in contract._texts(node):
            for parent, target in prose_bindings(passage):
                for name, role in (parent, target):
                    if (rid, name, role) not in by_pair:
                        count += 1
                        cid = f'{rid}:ui{count}'
                        entries[cid] = {'requirement': rid, 'name': name, 'role': role}
                        by_pair[rid, name, role] = cid
                scopes.setdefault(by_pair[(rid, *target)], set()).add(by_pair[(rid, *parent)])
    roles = {}
    for p in entries.values():
        roles.setdefault(p['name'].casefold(), set()).add(p['role'])
    declared_names = {p['name'] for p in entries.values()}
    literals, variants = {}, {}
    passages = []
    for rid, node in tree.nodes.items():
        for passage in contract._texts(node):
            passage = requirements.ui_passage(passage)
            passages.append(passage)
            previous, owner = None, None
            for match in contract.PAIR.finditer(passage):
                key = (rid, match[1], match[2].lower())
                cid = by_pair.get(key)
                if previous:
                    gap = passage[previous.end():match.start()]
                    if previous[2].lower() in CONTAINERS and CONTAINS.fullmatch(gap):
                        owner = by_pair.get((rid, previous[1], previous[2].lower()))
                    elif not NEXT.fullmatch(gap):
                        owner = None
                if owner and cid and owner != cid:
                    scopes.setdefault(cid, set()).add(owner)
                previous = match
            # Skip JSON and role annotations, which have their own IDs.
            for value in QUOTED.findall(literal_prose(contract.PAIR.sub('', passage))):
                if value != value.strip() or any(c in value for c in '{}<>'):
                    continue
                # A quoted case variant in prose can also be a locator name even without its own role annotation.
                kinds = roles.get(value.casefold(), ())
                if len(kinds) == 1 and value not in declared_names:
                    variants[rid, value] = next(iter(kinds))
                elif re.search(r'[^\w\s]', value):
                    literals[rid, value] = None
    for cid, owners in scopes.items():
        for number, owner in enumerate(sorted(owners), 1):
            entries[f'{cid}@{number}'] = {**entries[cid], 'scope': owner}
    counts = {}
    for rid, value in dict.fromkeys([*literals, *variants]):
        counts[rid] = counts.get(rid, 0) + 1
        cid = f'{rid}:text{counts[rid]}'
        entries[cid] = {'requirement': rid, 'name': value}
        if (rid, value) in variants:
            entries[cid]['role'] = variants[rid, value]

    # Only look for navigation predecessors for colliding spellings. Match the destination verbatim.
    spellings = {}
    for p in entries.values():
        if 'role' in p:
            spellings.setdefault((p['role'], p['name'].casefold()), set()).add(p['name'])
    for choices in spellings.values():
        if len(choices) < 2:
            continue
        for name in choices:
            predecessors = set()
            pattern = re.compile(r'(?:["“]([^"”\n]{1,80})["”]|\b([A-Z][\w-]*(?: [\w-]+){0,4}))'
                r'\s*(?:→|->| leads to )\s*["“]?' + re.escape(name) + r'(?!\w)')
            for passage in passages:
                predecessors.update(a or b for a, b in pattern.findall(passage))
            if predecessors:
                for p in entries.values():
                    if p['name'] == name:
                        p['after'] = sorted(predecessors)
    return entries


def app_file(entries):
    values = {cid: p['name'] for cid, p in entries.items()}
    return 'export const uiText = ' + json.dumps(values, ensure_ascii=False, indent=2) + ' as const;\n'


def test_index(entries):
    """Render each exact role, spelling and parent once, preserving every source ID."""
    # A bare ID can acquire one of its scoped variants during locator compilation.
    scoped_parents = {}
    for cid, entry in entries.items():
        if 'scope' in entry:
            scoped_parents.setdefault(cid.rsplit('@', 1)[0], []).append(entry['scope'])
    groups = {}
    for cid, entry in entries.items():
        fields = (entry.get('role'), entry['name'], entry.get('scope', ''), tuple(scoped_parents.get(cid, ())))
        groups.setdefault(fields, []).append(cid)
    rows = []
    for (role, name, parent, _), ids in groups.items():
        row = f'{ids[0]} {role or "text"} {json.dumps(name, ensure_ascii=False)} {parent}'.rstrip()
        if len(ids) > 1:
            row += ' | ' + json.dumps(ids[1:], ensure_ascii=False, separators=(',', ':'))
        rows.append(row)
    return '\n'.join(rows)


def instructions(entries):
    lines = ['Use the immutable uiText map from lib/source-copy for declared static names, keyed by the IDs above. '
        'For compound text, put the source separator in the DOM between fields, including when CSS separates them.']
    for cid, p in entries.items():
        if 'scope' in p or ':text' in cid or ':ui' in cid or 'after' in p:
            lines.append(f'{cid} = {json.dumps(p["name"], ensure_ascii=False)}' +
                (f' inside {p["scope"]}' if 'scope' in p else '')
                + (f' after {p["after"]}' if 'after' in p else ''))
    return '\n'.join(lines)


def browser_bindings(entries):
    """Probe explicitly named containers in reached states, independently of the test author's locators."""
    seen = set()
    result = []
    for p in entries.values():
        if 'scope' not in p:
            continue
        parent = entries[p['scope']]
        key = (parent['role'], parent['name'], p['role'], p['name'])
        if key not in seen:
            seen.add(key)
            result.append(key)
    return result
