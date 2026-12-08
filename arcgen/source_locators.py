"""Compile source IDs in generated acceptance tests to ordinary immutable Playwright locators."""

from bisect import bisect_right
import hashlib
import json
import re

from arcgen import locators


class SourceBindingError(ValueError):
    """The authored locator cannot be bound to the supplied source contracts."""

ID = r"""\s*(['"])([^'"\n]+)\1\s*"""
ROLE = re.compile(r'\.(?:bySource|getBySource)\s*\(' + ID + r'\)')
TEXT = re.compile(r'\bsourceText\(' + ID + r'\)')
STRINGS_COMMENTS = re.compile(r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`""")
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


def compile_test(text, entries, outcomes=None, file_inputs=None, *, bindings=None):
    """Resolve explicit source IDs; ordinary locators retain their authored names and scope."""
    if bindings is not None and bindings.get('sha256') != hashlib.sha256(text.encode()).hexdigest():
        raise SourceBindingError('Source-locator receiver evidence does not match this test module.')
    def receiver(match):
        if bindings is not None:
            return bindings['calls'].get(str(match.end()), 'unknown')
        # Standalone source-ID fragments have no fixture binder. Do not annotate
        # ordinary methods, and accept only the documented literal page root.
        return 'page' if re.search(r'(?<![\w$.])page$', text[:match.start()]) else 'unknown'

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

    def annotated(call, cid, match):
        label = f'arc-source {match.start()} {cid} {entries[cid]["role"]} {entries[cid]["name"]}'
        return call + f'.describe({json.dumps(label)})'

    def marked(call, cid, match):
        site = match.start()
        # A test can check that the required landmark is visible, then lose the
        # scope by clicking from page. Preserve it when both sources identify it.
        p = entries[cid]
        placements = outcomes.get(scenario_at(site), ()) if outcomes else ()
        if (placements and not p.get('scope') and receiver(match) == 'page'
                and re.match(r'\s*\.click\(\s*\)', text[match.end():])):
            prefix = text[max(0, site-500):site].rstrip().removesuffix('.') + '.'
            owner = None
            if (prior := VISIBLE_ROLE.search(prefix)) and re.search(r'\bexpect\(\s*page\.$', prefix[:prior.start()]):
                owner = (prior[2], locators._exact_literal(prior))
            elif (prior := VISIBLE_ID.search(prefix)) and re.search(r'\bexpect\(\s*page$', prefix[:prior.start()]):
                parent = entry(prior[2])
                if 'scope' not in parent:
                    owner = (parent.get('role'), parent['name'])
            if owner and any((c.get('actionScope'), c.get('scopeName')) == owner
                    and c.get('control') == [p['role'], p['name']] for c in placements):
                call = f'getByRole({json.dumps(owner[0])}, {{name: {json.dumps(owner[1])}, exact: true}}).' + call
        # A site identifies this immutable test action even if the test fails on a later step.
        return annotated(call, cid, match)

    def context_name(position, role, choices):
        prefix = text[max(0, position-500):position]
        prefix = prefix.rstrip().removesuffix('.') + '.'
        parent = None
        if match := OWNER.search(prefix):
            parent = (match[2], locators._exact_literal(match))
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
            prior = locators._exact_literal(match)
        elif match := PREVIOUS_ID.search(prefix):
            prior = entry(match[2])['name']
        if prior:
            names = {p['name'] for p in entries.values() if p.get('role') == role and p['name'] in choices
                and prior in p.get('after', ())}
            if len(names) == 1:
                return names.pop()
        return None

    def replace_call(m):
        name, role = locators._exact_literal(m), m[2]
        cid = ordinary.get((role, locators._key(name)), {}).get(name) if name is not None else None
        if (role in locators.CONTENT_NAMED or cid is None or bindings is None
                or receiver(m) not in {'page', 'locator'}):
            return m[0]
        # Matching a catalog name proves no requirement owner: the same control
        # can serve another view whose prose did not produce a separate entry.
        # Preserve the exact query and observation, without attributing a source ID.
        label = f'arc-locator {m.start()} {role} {name}'
        return m[0] + f'.describe({json.dumps(label)})'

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
        if owner is None and receiver(m) == 'page':
            # An explicit page-root lookup of a case variant must include its declared container.
            scoped = [key for key in entries if key.startswith(cid + '@')]
            if len(variants) > 1 and scoped:
                if len(scoped) > 1:
                    raise SourceBindingError(f'{cid} is declared in multiple containers. Choose a scoped ID: {scoped}')
                cid = scoped[0]
                owner = entries[cid]['scope']
        if owner:
            if receiver(m) != 'page':
                raise SourceBindingError(f'{cid} already includes its source container. Use it on a confirmed '
                    'fixture Page (including a Page-typed helper), or use the bare ID '
                    f'{cid.rsplit("@", 1)[0]} on your existing container. Do not add the container twice.')
            call = role_call(owner) + '.' + call
        return '.' + marked(call, cid, m)

    spans = list(STRINGS_COMMENTS.finditer(text))
    starts = [m.start() for m in spans]
    edits = []
    for pattern, expand in ((locators.CALL, replace_call), (ROLE, replace_id),
            (TEXT, lambda m: json.dumps(file_inputs[m[2]] if file_inputs and m[2] in file_inputs else entry(m[2])['name']))):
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
