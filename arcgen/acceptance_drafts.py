"""Reuse a checked part of one authored module, preserving its preamble and test order."""

import json
from pathlib import Path
import re

from arcgen import checks, contract, seeds, source_locators


def multiline_sources(scenarios):
    sources = {}
    for scenario in scenarios:
        steps = scenario.get('steps') or []
        if len(steps) != 1:
            continue
        step = {key.lower(): str(value) for key, value in steps[0].items()}
        when, then = step.get('when', ''), step.get('then', '')
        if (re.search(r'newline|line break|\\n|\n', when, re.I)
                and re.search(r'\b(?:displays?|shows?|contains?)\b[^.;]*\b(?:both|all) (?:content |text )?lines\b', then, re.I)
                and not re.search(r'\b(?:individually|independently|separate\w*|reverse\w*|sort\w*|rows?|items?|bullets?)\b', then, re.I)):
            sources[scenario['id']] = when
    return sources


def sequential_steps(scenarios):
    selected = {}
    for scenario in scenarios:
        for raw in scenario.get('steps') or []:
            step = {key.lower(): value for key, value in raw.items()}
            when = str(step.get('when', ''))
            if (step.get('id') and re.search(r'\b(?:select|click|activate|choose) each\b[^.;]*\bin turn\b', when, re.I)
                    and not re.search(r'\b(?:either|or|if|whichever)\b', when, re.I)):
                selected.setdefault(scenario['id'], set()).add(step['id'])
    return selected


def collection_limits(scenarios):
    """A unique visited/selected identity and a separate total limit in the same outcome."""
    result = {}
    numbers = dict(zip('zero one two three four five six seven eight nine ten'.split(), range(11)))
    member = (r'(?:exactly one (?:entry|record|item) for (?:that|the|each) [\w -]+?'
              r'|(?:exactly )?one (?:entry|record|item) per [\w -]+?)')
    bound = r'(?:no more than|at most|up to) (?P<number>\w+) (?:records|items|entries)(?: in total| overall)?'
    join = r'(?:,? with the (?:region|list|collection) containing|,? and) '
    for scenario in scenarios:
        for raw in scenario.get('steps') or []:
            step = {k.lower(): str(v) for k, v in raw.items()}
            then = step.get('then', '')
            collection = re.fullmatch(r'([^,;.]+?) (?:contains|shows|lists|displays|has) (.+?)\.?', then, re.I)
            if not collection or not step.get('id') or re.search(r'\b(?:if|unless|otherwise|except)\b', then, re.I):
                continue
            quantities = collection[2]
            match = re.fullmatch(member + join + bound, quantities, re.I) or re.fullmatch(bound + join + member, quantities, re.I)
            if not match:
                continue
            number = match['number'].lower()
            limit = int(number) if re.fullmatch(r'[0-9]{1,4}', number) else numbers.get(number, 0)
            if limit > 1:
                result.setdefault(scenario['id'], {})[step['id']] = {
                    'scope': collection[1].strip('"'), 'limit': limit, 'given': seeds.HEADER.split(step.get('given', ''), 1)[0]}
    return result


def keyboard_records(node):
    """Only ordinary record actions in one named collection, with no prescribed markup or key sequence."""
    text = node.text
    if not re.search(r'keyboard[- ](?:accessible|focusable|reachable)', text, re.I):
        return {}
    pairs = contract.PAIR.findall(text)
    scopes = {name for name, role in pairs if role in {'region', 'list', 'group', 'table'}}
    if len(scopes) != 1 or not any(role in {'button', 'link'} and re.search(r'<[^<>]+>|\{[^{}]+\}', name)
            for name, role in pairs):
        return {}
    scope = scopes.pop()
    result = {}
    for scenario in node.scenarios:
        steps = scenario.get('steps') or []
        if not steps:
            continue
        last = {k.lower(): str(v) for k, v in steps[-1].items()}
        then = last.get('then', '')
        if (last.get('id') and re.search(r'keyboard[- ](?:accessible|focusable|reachable)', then, re.I)
                and not re.search(r'\b(?:no|not|never|cannot|without|unless|if)\b', then, re.I)):
            result[scenario['id']] = {last['id']: {'scope': scope,
                'given': seeds.HEADER.split(last.get('given', ''), 1)[0]}}
    return result


def named_count_sources(node):
    """Bind an unchanged record count to the collection's own declared roles and name prefix."""
    contracts = []
    role_names = {'rows': 'row', 'listitems': 'listitem', 'groups': 'group', 'articles': 'article',
        'options': 'option', 'treeitems': 'treeitem'}
    for name, role in set(contract.PAIR.findall(node.text)):
        if role not in {'region', 'group', 'list', 'table', 'grid'}:
            continue
        pattern = (r'(?:^|[.\n]\s*)' + re.escape(name) + r' records (?:may be|are) ([\w ,]+?) named '
            r'["“]([\w -]+ )<[^<>"\n]+>["”](?=\.(?:\s|$)|\n|$)')
        for match in re.finditer(pattern, node.text):
            words = re.split(r',\s*(?:or\s+)?|\s+or\s+', match[1])
            if all(word in role_names for word in words):
                contracts.append({'scope': name, 'scopeRole': role, 'prefix': match[2],
                    'roles': sorted({role_names[word] for word in words})})
    if len(contracts) != 1:
        return {}
    source = contracts[0]
    count = r'(?:the list|' + re.escape(source['scope']) + r') count (?:is|remains|stays) unchanged\b'
    result = {}
    for scenario in node.scenarios:
        for step in scenario.get('steps') or []:
            outcome = str(step.get('Then', ''))
            if (scenario.get('id') and re.search(count, outcome, re.I)
                    and not re.search(r'\b(?:if|unless|otherwise|either|may|might)\b', outcome, re.I)):
                result[scenario['id']] = source
    return result


def reload_scopes(node):
    """A direct selection inside a named collection on the view the user just reloaded."""
    result = {}
    collections = {(name, role.lower()) for name, role in contract.PAIR.findall(node.text)
        if role.lower() in {'region', 'list', 'table', 'group', 'navigation'}}
    for scenario in node.scenarios:
        steps = scenario.get('steps') or []
        if len(steps) != 1 or not scenario.get('id'):
            continue
        when = ' '.join(str(steps[0].get('When', '')).split())
        if len(re.findall(r'\breload\b', when, re.I)) != 1 or re.search(
                r'\b(?:if|unless|optionally|may|or|without|instead)\b', when, re.I):
            continue
        move = re.search(r'(?:^|[.;]\s*)return (?:to )?["“]?([\w -]+?)["”]?,\s*reload,\s*'
            r'(?:select|choose|activate|open|click) (?:that|the saved|the new) (?:entry|item|record) '
            r'(?:from|in|inside) (?:the )?', when, re.I)
        if move:
            scopes = [(name, role) for name, role in collections if re.match(
                r'["“]?' + re.escape(name) + r'["”]?(?=[.,;]|$| and | then )', when[move.end():])]
            if len(scopes) == 1:
                result[scenario['id']] = {'view': move[1], 'scope': scopes[0]}
    return result


def normalize_records(output, text, limits, keyboard=None, named_counts=None, reloads=None):
    counts = limits if 'toHaveCount' in text else {}
    tab = (keyboard or {}) if 'tabindex' in text.lower() else {}
    named = (named_counts or {}) if 'getByText' in text and '.count(' in text else {}
    reloads = (reloads or {}) if '.reload(' in text else {}
    if not any(sid in text for sid in (*counts, *tab, *named, *reloads)) or not (output / 'node_modules/typescript').is_dir():
        return text
    return _normalize(output, text, {'counts': counts, 'tab': tab, 'named': named, 'reloads': reloads}, '--record')


def normalize_multiline(output, text, sources):
    if ('getByText' not in text or not any(sid in text for sid in sources)
            or not (output / 'node_modules/typescript').is_dir()):
        return text
    return _normalize(output, text, sources, '--multiline')


def fixture_test_import(output, text, app_install):
    if not re.search(r'\bimport\s+test\b', text):
        return text
    if app_install is not None:
        app_install.result()
    if not (output / 'node_modules/typescript').is_dir():
        return text
    return _normalize(output, text, {}, '--fixture-test-import')


def independent_groups(output, text, app_install):
    if 'serial' not in text or 'describe' not in text:
        return text
    if app_install is not None:
        app_install.result()
    if not (output / 'node_modules/typescript').is_dir():
        return text
    return _normalize(output, text, {}, '--independent-groups')


def fixture_role_calls(output, text, app_install):
    if '.byRole' not in text:
        return text
    if app_install is not None:
        app_install.result()
    if not (output / 'node_modules/typescript').is_dir():
        return text
    return _normalize(output, text, {}, '--fixture-roles')


def source_text_arguments(output, text, app_install):
    if not re.search(r'\bsourceText\s*\(\s*[a-zA-Z_$]', text):
        return text
    if app_install is not None:
        app_install.result()
    if not (output / 'node_modules/typescript').is_dir():
        return text
    return _normalize(output, text, {}, '--source-text')


def verify_source_text(output, compiled):
    if 'sourceText' in compiled:
        code, _ = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve()),
            '--verify-source-text'], output, timeout=15, input_text=compiled)
        if code:
            raise source_locators.SourceBindingError(
                'Could not verify every sourceText call. Use a quoted source ID directly at each use.')


_LITERAL_IMPORT = re.compile(r"""\s*import\s*(?:\{[\w\s,$]+\}\s*from\s*)?(['"])([^'"\\\r\n]+)\1\s*;?""")


def module_paths(output, text, app_install):
    """Read actual module references without treating words in button names as imports."""
    paths = []
    end = 0
    while match := _LITERAL_IMPORT.match(text, end):
        paths.append(match[2])
        end = match.end()
    if not re.search(r'\b(?:import|export)\b', text[end:]):
        return paths
    if app_install is not None:
        app_install.result()
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve()),
        '--module-paths'], output, timeout=15, input_text=text)
    if code:
        raise ValueError('Could not parse the test module to verify its imports.')
    return json.loads(result)


def browser_types(output, text, app_install):
    imported_type = 'playwright' in text and re.search(r'\bimport\s*(?:\(|\btype\b)', text)
    if not imported_type and not re.search(r'\btypeof\s+page\s*\.', text):
        return text
    if app_install is not None:
        app_install.result()
    if not (output / 'node_modules/typescript').is_dir():
        return text
    return _normalize(output, text, {}, '--browser-types')


def _normalize(output, text, sources, mode):
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve()), mode],
        output, timeout=15, input_text=json.dumps({'text': text, 'sources': sources}))
    if code:
        return text
    try:
        normalized = json.loads(result)
    except ValueError:
        return text
    return normalized if isinstance(normalized, str) else text


_CAPTION = re.compile(r"(?:Here(?:'s| are| is)|These|This|The|I(?:'ll)?) [\w ,'\-]{1,170}[.:!]")


def module_text(response):
    """Read a single fenced TS module with an optional short natural-language caption."""
    text = response.strip()
    if '```' not in text:
        return text
    fences = list(re.finditer(r'^```([^\r\n]*)\r?$', text, re.MULTILINE))
    # An author may fence the fixture import alone, then repeat it in the actual module.
    if len(fences) in (3, 4) and fences[0].start() == 0:
        opening, closing, module = fences[:3]
        prelude = text[opening.end():closing.start()].strip()
        if (opening[1].strip().lower() in ('ts', 'typescript', '') and not closing[1].strip()
                and not text[closing.end():module.start()].strip()
                and module[1].strip().lower() in ('ts', 'typescript', '')
                and re.fullmatch(r"import\s*\{[\w\s,]+\}\s*from\s*(['\"])\.\./harness/acceptance_fixture\.cjs\1;?", prelude)
                and text[module.end():].lstrip().split('\n', 1)[0].rstrip('\r') == prelude):
            return module_text(text[module.start():])
    if len(fences) == 2:
        opening, closing = fences
        if opening[1].strip().lower() in ('ts', 'typescript', '') and not closing[1].strip():
            captions = [text[:opening.start()].strip(), text[closing.end():].strip()]
            if all(not c or _CAPTION.fullmatch(c) for c in captions):
                return text[opening.end():closing.start()].strip()
    # A marked prefix from an interrupted reply can still have only its opening fence.
    if len(fences) == 1 and fences[0][1].strip().lower() in ('ts', 'typescript', ''):
        caption = text[:fences[0].start()].strip()
        body = text[fences[0].end():].strip()
        if not caption or (_CAPTION.fullmatch(caption) and re.search(r'(?:^|\n)// end-test \S+$', body)):
            return body
    if len(fences) == 1 and fences[0].end() == len(text) and not fences[0][1].strip():
        return text[:fences[0].start()].strip()
    return text


class MissingCallback(Exception):
    """A direct singleton reply contained only the fixture import or its end marker."""


def empty_declaration(text, sid):
    module = module_text(text)
    return bool(re.fullmatch(r"\s*(?:import\s*\{[\w\s,]*\}\s*from\s*(['\"])"
        r"\.\./harness/acceptance_fixture\.cjs\1\s*;?\s*)?(?://\s*end-test\s+" + re.escape(sid) + r"\s*)?", module))


CALLBACK_IMPORTS = 'test, expect, expectExactText, expectTextToken, expectRecordSet, expectNamedRecordSet, expectAcrossReload, chooseOptionByLabel, expectSelectedLabel'


def clipboard_copies(node):
    """Scope plain-text copy guidance to a workflow that mentions clipboard permission."""
    for scenario in node.scenarios:
        steps = [{k.lower(): str(v) for k, v in step.items()} for step in scenario.get('steps') or []]
        clauses = re.split(r'[.!?;\n]', '\n'.join([node.text] + [step.get('given', '') for step in steps]))
        permission = [c for c in clauses if 'clipboard' in c.lower() and re.search(r'\bpermissions?\b', c, re.I)]
        if not permission or any(re.search(r"\b(?:denied|denies|without|never|not|blocked|revoked)\b|n't\b",
                                           clause, re.I) for clause in permission):
            continue
        if any(re.search(r'\bcop(?:y|ying|ied|ies)\b', step.get('when', ''), re.I) for step in steps):
            yield scenario['id']


def external_pastes(node):
    """Only a positive external paste action. Internal copy/cut carries its own clipboard state."""
    clauses = re.split(r'[.;!?\n]', node.text.split('Seed prerequisites')[0])
    if not any(re.search(r'\b(?:external|system|OS) clipboard\b', clause, re.I)
               and not re.search(r"\b(?:not|never|unsupported|disabled|without|cannot|can't)\b", clause, re.I)
               for clause in clauses):
        return {}
    actions = {}
    for scenario in node.scenarios:
        steps = scenario.get('steps') or []
        if len(steps) != 1:
            continue
        step = {k.lower(): str(v) for k, v in steps[0].items()}
        when = step.get('when', '')
        if (re.match(r'^(?:the user pastes|paste)\s+', when, re.I)
                and not re.search(r'\b(?:cop(?:y|ied|ies)|cut|cuts|either|optionally)\b', when + ' ' + step.get('given', ''), re.I)
                and not re.search(r'\bor\s+(?:manually\s+)?(?:typ(?:e|es)|enter(?:s)?|fill(?:s)?|upload(?:s)?)\b', when, re.I)):
            menu = re.search(r'\b(?:via|using|from) (?:the |a )?(?:(?:[\w-]+ )?context )?menu\b', when, re.I)
            actions[scenario['id']] = 'menu' if menu else 'either'
    return actions


def paste_instructions(actions, selected):
    wanted = [sid for sid in selected if sid in actions]
    if not wanted:
        return ''
    return ('\nExternal clipboard scenarios ' + ', '.join(wanted) + ': import pasteExternalText from the fixture. '
            'Select the destination and await pasteExternalText(page, text) once with the whole payload, '
            'preserving tabs, newlines and empty fields. For a context-menu step open the menu and pass '
            'its paste command locator as the third argument. Then check the actual result.')


def paste_actions(output, text, parts):
    if parts:
        return parts['externalPastes']
    # A complete module may contain shared functions after a test. It cannot
    # be sliced for recovery, but its actions can still be resolved in place.
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve()), '--actions'],
                              output, timeout=15, input_text=text)
    if code:
        raise ValueError('Could not check the external clipboard action in this test module.')
    return json.loads(result)


def referenced_requirements(step, tree):
    refs = [m[1] for ref in step.get('references') or []
        if (m := re.fullmatch(r'\\ref\[requirement\]\(([^)]+)\)', str(ref))) and m[1] in tree.nodes]
    return list(dict.fromkeys(refs))


def setup_dependencies(node, tree):
    return tuple(dict.fromkeys(rid for rid in node.dependencies if rid in tree.nodes and rid != node.id))


def reference_context(nodes, selected, tree):
    """Keep explicit cross-references attached to the steps assigned to this writer."""
    scopes = []
    dependencies = {}
    for node in nodes:
        rows = []
        for scenario in node.scenarios:
            if scenario['id'] not in selected:
                continue
            steps = scenario.get('steps') or []
            if not steps:
                rows.append((scenario['id'], ()))
            for number, step in enumerate(steps, 1):
                refs = tuple(rid for rid in referenced_requirements(step, tree) if rid != node.id)
                scope = scenario['id'] if len(steps) == 1 else f"{scenario['id']} step {number}"
                rows.append((scope, refs))
                if not refs and (prerequisites := setup_dependencies(node, tree)):
                    dependencies.setdefault(prerequisites, set()).add(node.id)
        distinct = {refs for _, refs in rows}
        if len(distinct) == 1:
            scopes.append((node.id, rows[0][1]))
        else:
            scopes.extend(rows)
    extra = ''
    if dependencies:
        extra = '\nFor setup use the referenced feature\'s documented navigation when the Given leaves the route open. ' \
            'Preserve any explicitly required starting view and controls. Feature dependencies for steps without a reference:\n' + '\n'.join(
                f"{', '.join(sorted(labels))} -> " + ', '.join(f'{rid} ({tree.nodes[rid].name})' for rid in refs)
                for refs, labels in dependencies.items())
    if not any(refs for _, refs in scopes):
        return extra
    if len({refs for _, refs in scopes}) == 1:
        return '\nReferenced requirements: ' + ', '.join(scopes[0][1]) + extra
    owners = {}
    for scope, refs in scopes:
        if refs:
            owners.setdefault(refs, []).append(scope)
    return '\nReferenced requirements by source ID:\n' + '\n'.join(
        f"{', '.join(labels)} -> {', '.join(refs)}" for refs, labels in owners.items()) + extra


def callback_assignment(scenario, tree, imports=CALLBACK_IMPORTS, owner=None):
    step = {k.lower(): v for k, v in scenario['steps'][0].items()}
    lines = [f"Write the executable body for {scenario['id']} ({scenario.get('name') or scenario['id']}).",
        f"In scope: page, {imports}. Use await test.step with source ID {step['id']}.",
        "Perform the setup and actions, then assert the observable results. Define needed helpers inside the body."]
    for clause in ('given', 'when', 'then'):
        value = step[clause].strip()
        if len(value) > 1000:
            value = f"Use the full {clause.title()} clause of {step['id']} in the shared source."
        lines.append(clause.title() + ': ' + value)
    refs = referenced_requirements(step, tree)
    if refs:
        lines.append("Referenced requirements in the shared source: " + ', '.join(
            f'{rid} ({tree.nodes[rid].name})' for rid in refs))
    elif owner and (deps := setup_dependencies(owner, tree)):
        lines.append("For unspecified setup navigation consult " + ', '.join(
            f'{rid} ({tree.nodes[rid].name})' for rid in deps))
    return '\n'.join(lines)


def callback_module(scenario, text, imports=CALLBACK_IMPORTS):
    body = module_text(text)
    if re.match(r'import\b', body):
        return body  # A complete standalone replacement still receives the same checks.
    sid = scenario['id']
    title = json.dumps(sid + ' ' + (scenario.get('name') or 'scenario'), ensure_ascii=False)
    return (f"import {{{imports}}} from '../harness/acceptance_fixture.cjs';\n"
        f"test({title}, async ({{page}}) => {{\n{body}\n}});\n// end-test {sid}")


class ScopedRetry(Exception):
    def __init__(self, original, kept, pending, error):
        super().__init__(str(error))
        self.original, self.kept, self.pending = original, kept, pending
        self.reused = list(kept)
        self.required_helpers = getattr(error, 'required_helpers', ())

    def fixture_helper(self, helper):
        """Make a required helper available without replacing any shared binding."""
        for source, local in self.original['imports']:
            if source == helper:
                return local
        source = self.original['header'] + '\n'.join(self.original['bodies'].values())
        local, suffix = helper, 1
        while re.search(r'\b' + re.escape(local) + r'\b', source):
            suffix += 1
            local = helper + str(suffix)
        imported = helper if helper == local else helper + ' as ' + local
        self.original['header'] = ("import {" + imported + "} from '../harness/acceptance_fixture.cjs';\n"
                                   + self.original['header'])
        self.original['imports'].append([helper, local])
        return local

    def merge(self, parts, ids, usable, save):
        if not parts:
            raise ValueError('Expected literal top-level test declarations.')
        bodies = parts['bodies']
        if not bodies.keys() <= set(ids):
            raise ValueError('Replacement contains an unassigned scenario.')
        original = self.original
        same_imports = parts['importsOnly'] and all(item in original['imports'] for item in parts['imports'])
        if not same_imports and parts['header'].strip() != original['header'].strip():
            if set(bodies) != set(ids):
                raise ValueError('The replacement changed the shared preamble.')
            save(parts['header'], {sid: bodies[sid] for sid in ids})
            self.reused = []
            return list(ids)
        fixes = usable(original['header'], {sid: bodies[sid] for sid in self.pending if sid in bodies})
        if not fixes:
            raise ValueError('No requested correction passed source checks.')
        merged = {**self.kept, **fixes}
        ordered = {sid: merged[sid] for sid in ids if sid in merged}
        return list(save_subset(original['header'], ordered, fixes, save))


class InvalidScenarios(ValueError):
    def __init__(self, message, affected, *, required_helpers=()):
        super().__init__(message)
        self.affected = set(affected)
        self.required_helpers = required_helpers


class TestTypeError(InvalidScenarios):
    def __init__(self, output, path, source, diagnostics, *, problem='Incomplete standalone test module'):
        matches = [m for line in diagnostics.splitlines() if (m := checks.TSC_LINE.match(line.strip()))
            and (output / m['path']).resolve() == path.resolve()]
        parts = split(output, source) if matches else None
        points = [[int(m['line']), int(m['col'])] for m in matches]
        super().__init__(problem + ': ' + diagnostics[-800:], [sid for sid, start, end in (parts or {}).get('ranges', ())
            if any(start <= point < end for point in points)])


def has_source_step(titles, step):
    return any(re.search(r'(?<![\w.-])' + re.escape(step) + r'(?![\w.-])', title) for title in titles)


def without_grouped_bypasses(output, text, expected, forbidden, draft_steps):
    """Remove only individually identified tests, leaving every group's setup intact."""
    if not (output / 'node_modules/typescript').is_dir():
        return None
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve()),
        '--grouped-declarations'], output, timeout=15, input_text=text)
    if code:
        return None
    chunks = json.loads(result)
    declarations = [chunk for chunk in chunks if chunk[0] is not None]
    ids = [chunk[0] for chunk in declarations]
    if len(ids) != len(expected) or set(ids) != expected:
        return None
    removed = [sid for sid, body, checked, titles in declarations if re.search(forbidden, body)
        or not checked or (draft_steps and not has_source_step(titles, draft_steps[sid]))]
    if not removed or len(removed) == len(ids):
        return None
    clean = ''.join(chunk[1] for chunk in chunks if chunk[0] not in removed)
    return None if re.search(forbidden, clean) else (clean, removed)


def split(output, text):
    if not (output / 'node_modules/typescript').is_dir():
        return None
    text = module_text(text)
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve())],
        output, timeout=15, input_text=text)
    if code:
        return None
    try:
        parts = json.loads(result)
    except ValueError:
        return None
    parts['bodies'] = dict(parts['bodies'])
    return parts


def save_subset(header, bodies, candidates, save, *, rejected=None):
    """Allow one local recheck for diagnostics inside specific new test declarations."""
    try:
        save(header, bodies)
    except InvalidScenarios as error:
        if not error.affected or not error.affected < candidates.keys():
            raise
        if rejected is not None:
            rejected.append(error)
        bodies = {sid: body for sid, body in bodies.items() if sid not in error.affected}
        save(header, bodies)
    return bodies
