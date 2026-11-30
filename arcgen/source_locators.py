"""Compile source IDs in generated acceptance tests to ordinary immutable Playwright locators."""

from bisect import bisect_right
import json
import re

from arcgen import contract, locators


class SourceBindingError(ValueError):
    """The authored locator cannot be bound to the supplied source contracts."""

ID = r"""\s*(['"])([^'"\n]+)\1\s*"""
ROLE = re.compile(r'\.(?:bySource|getBySource)\s*\(' + ID + r'\)')
TEXT = re.compile(r'\bsourceText\(' + ID + r'\)')
STRINGS_COMMENTS = re.compile(r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`""")
LITERAL_TEXT = re.compile(r"""getByText\(\s*(['"])([^'"\\\n]+)\1\s*(?:,\s*\{\s*exact\s*:\s*(?:true|false)\s*\}\s*)?\)""")
TEST_TITLE = re.compile(r"""^\s*test\(\s*['"`]([^\s'"`]+)\s""", re.M)
# Prefer an explicitly named owner when a test already scopes its role call to it.
CHAIN = r'\s*\.\s*$'
CLICK = r'\s*\.click\(\s*\)\s*;?\s*(?:await\s+)?[\w$]+\.\s*$'
OWNER = re.compile(locators.CALL.pattern + CHAIN)
OWNER_ID = re.compile(ROLE.pattern + CHAIN)
PREVIOUS_CLICK = re.compile(locators.CALL.pattern + CLICK)
PREVIOUS_ID = re.compile(ROLE.pattern + CLICK)
VISIBLE_BEFORE_CLICK = r'\s*\)\s*\.toBeVisible\(\s*\)\s*;?\s*await\s+page\s*\.\s*$'
VISIBLE_ROLE = re.compile(locators.CALL.pattern + VISIBLE_BEFORE_CLICK)
VISIBLE_ID = re.compile(ROLE.pattern + VISIBLE_BEFORE_CLICK)
IMAGE_KINDS = ('logo', 'icon', 'illustration', 'image')
PROSE_IMAGE = re.compile(r'\b(?:[Aa]n?|[Tt]he) ((?:[A-Z0-9][\w-]* ){1,5}(?:' + '|'.join(IMAGE_KINDS) + r'))\b')
EXPLICIT_ALT = re.compile(r'\b(?:alt(?:ernative)? text\b|alt\s*=|aria-label\b|decorative\b)', re.I)


def scenario_spellings(tree):
    return {s['id']: '\n'.join(str(v).split('Seed prerequisites')[0] for step in s.get('steps', [])
            for k, v in step.items() if k.lower() in {'given', 'when', 'then'})
        for node in tree.nodes.values() for s in node.scenarios if 'id' in s}


def named_images(tree):
    """Bind a shortened image name only where the description and expected outcome name the same image."""
    result = {}
    for node in tree.nodes.values():
        phrases = {name for name, role in contract.PAIR.findall(node.text) if role.lower() == 'img'
                   and name.rpartition(' ')[2] in IMAGE_KINDS and ' ' in name and not re.search('[<{]', name)}
        if (re.search(r'\bimages (?:expose|use|have) (?:those|these) names\b', node.text, re.I)
                and not EXPLICIT_ALT.search(node.text)):
            phrases.update(PROSE_IMAGE.findall(node.text))
        if not phrases:
            continue
        for scenario in node.scenarios:
            clauses = [(k.lower(), str(v).split('Seed prerequisites')[0]) for step in scenario.get('steps', [])
                       for k, v in step.items() if k.lower() in {'given', 'when', 'then'}]
            if any(EXPLICIT_ALT.search(v) for _, v in clauses):
                continue
            expected = ' '.join(v for k, v in clauses if k == 'then')
            aliases = {}
            for phrase in phrases:
                if re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', expected):
                    aliases.setdefault(phrase.rsplit(' ', 1)[0], set()).add(phrase)
            names = {short: next(iter(full)) for short, full in aliases.items() if len(full) == 1}
            if names and 'id' in scenario:
                result[scenario['id']] = names
    return result


def compile_test(text, entries, scenarios, outcomes=None, image_names=None, file_inputs=None):
    """Resolve ambiguous legacy calls from a named owner or source scenario. Shared helpers must bind explicitly."""
    ordinary = {}
    for cid, p in entries.items():
        if 'role' in p and 'scope' not in p:
            ordinary.setdefault((p['role'], locators._key(p['name'])), {}).setdefault(p['name'], cid)
    # Helpers declared between tests have no owning scenario.
    blocks = [(m.start(), TEST_TITLE.match(text, m.start())) for m in re.finditer(r'^(?=[^\s})])', text, re.M)]

    def scenario_at(position):
        title = next((title for pos, title in reversed(blocks) if pos <= position), None)
        return title[1] if title else None

    def entry(cid):
        if cid not in entries:
            raise SourceBindingError(f'Unknown source ID {cid!r}. Copy a listed source ID. If no ID is listed '
                'for this control, use its exact Playwright locator from the source.')
        return entries[cid]

    def role_call(cid):
        p = entry(cid)
        if 'role' not in p:
            raise SourceBindingError(f'{cid} is literal text; use sourceText({cid!r}).')
        return f'getByRole({json.dumps(p["role"])}, {{name: {json.dumps(p["name"])}, exact: true}})'

    def marked(call, cid, match):
        site = match.start()
        # A test can check that the required landmark is visible, then lose the
        # scope by clicking from page. Preserve it when both sources identify it.
        p = entries[cid]
        placements = outcomes.get(scenario_at(site), ()) if outcomes else ()
        if placements and not p.get('scope') and re.match(r'\s*\.click\(\s*\)', text[match.end():]):
            prefix = text[max(0, site-500):site].rstrip().removesuffix('.') + '.'
            owner = None
            if (prior := VISIBLE_ROLE.search(prefix)) and re.search(r'\bexpect\(\s*page\.$', prefix[:prior.start()]):
                owner = (prior[2], locators._literal(prior))
            elif (prior := VISIBLE_ID.search(prefix)) and re.search(r'\bexpect\(\s*page$', prefix[:prior.start()]):
                parent = entry(prior[2])
                if 'scope' not in parent:
                    owner = (parent.get('role'), parent['name'])
            if owner and any((c.get('actionScope'), c.get('scopeName')) == owner
                    and c.get('control') == [p['role'], p['name']] for c in placements):
                call = f'getByRole({json.dumps(owner[0])}, {{name: {json.dumps(owner[1])}, exact: true}}).' + call
        # A site identifies this immutable test action even if the test fails on a later step.
        label = f'arc-source {site} {cid} {entries[cid]["role"]} {entries[cid]["name"]}'
        return call + f'.describe({json.dumps(label)})'

    def context_name(position, role, choices):
        prefix = text[max(0, position-500):position]
        prefix = prefix.rstrip().removesuffix('.') + '.'
        parent = None
        if match := OWNER.search(prefix):
            parent = (match[2], locators._literal(match))
        elif match := OWNER_ID.search(prefix):
            p = entry(match[2])
            parent = (p.get('role'), p['name'])
        if parent:
            names = {p['name'] for p in entries.values() if p.get('scope') and p.get('role') == role
                and p['name'] in choices and (entries[p['scope']]['role'], entries[p['scope']]['name']) == parent}
            if len(names) == 1:
                return names.pop()
        prior = None
        if match := PREVIOUS_CLICK.search(prefix):
            prior = locators._literal(match)
        elif match := PREVIOUS_ID.search(prefix):
            prior = entry(match[2])['name']
        if prior:
            names = {p['name'] for p in entries.values() if p.get('role') == role and p['name'] in choices
                and prior in p.get('after', ())}
            if len(names) == 1:
                return names.pop()
        return None

    def replace_call(m):
        name, role = locators._literal(m), m[2]
        choices = ordinary.get((role, locators._key(name)), {}) if name else {}
        if image_names and role == 'img' and m[3] and not choices:
            full = image_names.get(scenario_at(m.start()), {}).get(name)
            if full and re.match(r'\s*\)\s*\.toBeVisible\(\s*\)', text[m.end():]):
                return f'getByRole("img", {{name: {json.dumps(full)}, exact: true}})'
        if role in locators.CONTENT_NAMED or not choices:
            return m[0]
        if len(choices) == 1:
            cid = next(iter(choices.values()))
        elif local := context_name(m.start(), role, choices):
            cid = choices[local]
        else:
            source = scenarios.get(scenario_at(m.start()), '')
            names = [n for n in choices if re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', source)]
            if len(names) != 1:
                raise SourceBindingError(f'Ambiguous {role} {name!r}. Select the source ID for its location and use '
                    f'page.bySource("ID") or locator.bySource("ID"): {choices}. Use page.bySource for a scoped ID.')
            cid = choices[names[0]]
        return marked(role_call(cid), cid, m)

    def replace_id(m):
        cid = m[2]
        call = role_call(cid)
        p = entries[cid]
        variants = ordinary[(p['role'], locators._key(p['name']))]
        if len(variants) > 1:
            local = context_name(m.start(), p['role'], variants)
            if local and local != p['name']:
                raise SourceBindingError(f'{cid} names {p["name"]!r}, but this source location requires {local!r} '
                    f'({variants[local]}). Use its source ID.')
        owner = p.get('scope')
        if owner is None and re.search(r'\bpage$', text[:m.start()]):
            # An explicit page-root lookup of a case variant must include its declared container.
            scoped = [key for key in entries if key.startswith(cid + '@')]
            if len(variants) > 1 and scoped:
                if len(scoped) > 1:
                    raise SourceBindingError(f'{cid} is declared in multiple containers. Choose a scoped ID: {scoped}')
                cid = scoped[0]
                owner = entries[cid]['scope']
        if owner:
            call = role_call(owner) + '.' + call
        return '.' + marked(call, cid, m)

    def literal_text(m):
        # Restore outer brackets only with independent scenario evidence. A bare code can be valid elsewhere.
        written = m[2]
        source = scenarios.get(scenario_at(m.start()), '')
        if not source or written in {p['name'] for p in entries.values()}:
            return m[0]
        candidates = {p['name'] for p in entries.values() if 'role' not in p and
            p['name'] in source and (p['name'][0], p['name'][-1]) in {('(', ')'), ('[', ']')}
            and p['name'][1:-1] == written}
        if len(candidates) == 1:
            return f'getByText({json.dumps(candidates.pop())}, {{exact: true}})'
        return m[0]

    spans = list(STRINGS_COMMENTS.finditer(text))
    starts = [m.start() for m in spans]
    edits = []
    for pattern, expand in ((locators.CALL, replace_call), (ROLE, replace_id),
            (TEXT, lambda m: json.dumps(file_inputs[m[2]] if file_inputs and m[2] in file_inputs else entry(m[2])['name'])),
            (LITERAL_TEXT, literal_text)):
        for match in pattern.finditer(text):
            i = bisect_right(starts, match.start()) - 1
            if i >= 0 and spans[i].end() > match.start():
                continue
            replacement = expand(match)
            if replacement != match[0]:
                edits.append((match.start(), match.end(), replacement))
    for marker in re.finditer(r'\.(?:bySource|getBySource)\s*\(|\bsourceText\s*\(', text):
        i = bisect_right(starts, marker.start()) - 1
        if i >= 0 and marker.start() < spans[i].end():
            continue
        if not (ROLE.match(text, marker.start()) or TEXT.match(text, marker.start())):
            raise SourceBindingError('bySource and sourceText take a quoted constant ID; expand dynamic helpers per location.')
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text
