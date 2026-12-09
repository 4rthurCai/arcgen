"""Compile explicit scenario postconditions that a generated test might only check in part."""

import json
import re

from arcgen import contract, requirements

# Only the last step's positive, observable UI state can be checked after the test body.
NAME = r'[^"\n,;:.()]{1,80}?'
SCOPE = r'(?:dialog|region|group|navigation|toolbar|menu|form)'
PARENT = re.compile(rf'^(?:The )?"?({NAME})"?\s*(?:\((?:role=)?({SCOPE})\)|\s+({SCOPE}))'
                    r'\s+(?:displays|shows|contains|includes)\s+(.+)$', re.I)
CHILD_ROLES = {'image': 'img', 'heading': 'heading', 'button': 'button', 'link': 'link', 'tab': 'tab'}
ROLE = '|'.join(CHILD_ROLES)
SHARED_NAME = re.compile(rf'^"?({NAME})"?\s+({ROLE})\s*(?:/|and)\s*({ROLE})(?=,|;|\.|$)', re.I)
NAMED_CHILD = re.compile(rf'^(?:an? |the )?({ROLE}) (?:named|called|labelled|labeled) ["“]([^"”\n]+)["”]$', re.I)
# Only a quoted literal or a compact identifier supplies a child's name independently of its content.
DISPLAYED_VALUE = re.compile(rf'^(?:The )?["“]?({NAME})["”]?\s+({SCOPE})\s+'
    r'(?:opens with|contains|shows)\s+(?:an? |the )?("[^"\n]+"|“[^”\n]+”|[\w-]+)\s+'
    r'(button|link|tab|option)\s+(?:displaying|showing)\s+'
    r'("[^"\n]+"|“[^”\n]+”|[$€£¥￥₹]\s*\d+(?:[.,]\d+)*)\.?$', re.I)
QUOTED = re.compile(r'["“]([^"”\n]{1,180})["”]')
MONEY = re.compile(r'[$€£¥￥₹]\s*\d')
WORDS = re.compile(r'\d+(?:\.\d+)?|[^\W\d_]+|[$€£¥￥₹%]', re.UNICODE)
# Nothing here supplies a default field, role, query, item label, currency or literal display format.
REPEAT = re.compile(rf'(?:Enter|Type) ("?[^,;\s]+"?) in (?:the )?"?({NAME})"?,\s*'
    r'(?:choose|select) (.+?),\s*(?:then )?repeat with ("?[^,;\s]+"?) and (?:choose|select) the same suggestion\.?', re.I)
EACH = re.compile(r'Each query shows (.+?) and exactly one (.+?) (button|option);\s*'
    r'(?:choosing|selecting) it sets (.+?) to (?:canonical )?(.+?)\.?', re.I)
LEAVES_STATE = re.compile(r'\b(?:after|before|then|until|navigate[sd]?|redirect(?:ed|s)?|return(?:s|ed)? to|reload(?:s|ed)?|close[sd]?)\b', re.I)
APPEARS = re.compile(r'^(?:["“]([^"”]+)["”]|([A-Z][^\n;]{1,94}?))\s+appears\b')


def _result_rows(then, description):
    """An explicit result count, complete ID list and named columns identify one table at the final state."""
    if (not re.search(r'\bindependently identifiable\b', description, re.I)
            or re.search(r'\b(?:if|unless|either|optional|may|might)\b', then, re.I)):
        return []
    match = re.search(r'\b(\d+) (?:results?|rows?|records?) (?:appear|are (?:shown|displayed)) with exactly ([^;.]+)[;.]', then, re.I)
    headers = re.search(r'(?:^|;\s*)([^;]+?) columns are visible\.?$', then, re.I)
    if not match or not headers:
        return []
    # Role annotations and explicitly quoted header lists preserve names containing "and", "/" or commas.
    header_text = headers[1].strip()
    columns = QUOTED.findall(header_text)
    if columns:
        parts = QUOTED.split(header_text)
        separators = [re.sub(r'^\s*\(role=columnheader\)', '', part, flags=re.I).strip() for part in parts[2::2]]
        if parts[0].strip() or separators[-1] or not all(part in {',', '/', 'and', ', and'} for part in separators[:-1]):
            return []
    else:
        # Unquoted slash lists can begin with other visible controls before the first header.
        columns = [s.strip() for s in header_text.split('/')]
        if ',' in columns[0]:
            columns = columns[1:]
        if not all(re.fullmatch(r'[\w .()-]+', s) for s in columns):
            return []
    ids = re.split(r',\s*(?:and\s+)?|\s+and\s+', match[2])
    # Without a declared identity field, scanning every cell for short numbers or ordinary names
    # could match a quantity or a description. The test writer can bind such identities to their field.
    if (len(set(columns)) < 2 or len(ids) != int(match[1]) or len(set(ids)) != len(ids)
            or not all(re.fullmatch(r'[\w-]+', value) and any(c.isalpha() for c in value)
                       and any(c.isdigit() for c in value) for value in ids)):
        return []
    return [{'columns': columns, 'rowIds': ids}]


_RECORD_TEMPLATE = re.compile(r'\b(listitem|row|option)s? (?:uniquely )?named ["“]([^"”\n]*?(?:<[^<>\n]+>|\{[^{}\n]+\})[^"”\n]*)["”]', re.I)
_ORDER_SCOPES = {'table', 'list', 'listbox', 'grid', 'region', 'group'}


def _same_collection_records(node, tree, scope, ids):
    """A sibling can identify the same collection through an exact, local enumeration of its members."""
    member = '(?:' + '|'.join(map(re.escape, ids)) + ')'
    separator = r'(?:,\s*(?:and\s+)?|\s+and\s+)'
    exact = re.compile(r'\b(?:contains|shows|lists|displays|has) exactly ('
        + member + '(?:' + separator + member + r')+)(?=\s+with\b|[.;]|$)', re.I)
    for sibling in tree.nodes.values():
        if sibling.parent != node.parent or sibling.id == node.id or not _RECORD_TEMPLATE.search(sibling.text):
            continue
        containers = {(m[2].lower(), m[1]) for m in contract.PAIR.finditer(sibling.text)
            if m[2].lower() in _ORDER_SCOPES}
        if containers != {scope}:
            continue
        for match in contract.PAIR.finditer(sibling.text):
            if (match[2].lower(), match[1]) != scope:
                continue
            clause = re.split(r'[.!?](?:\s|$)|\n', sibling.text[match.end():], 1)[0]
            if re.search(r'\b(?:if|unless|might|may|optionally|instead|except|not|never)\b', clause, re.I):
                continue
            if (found := exact.search(clause)) and sorted(re.split(separator, found[1], flags=re.I)) == sorted(ids):
                yield sibling.text
                break


def _ordered_records(then, refs, node, tree):
    """Bind a complete final order to the collection and record names specified by the source."""
    order = re.fullmatch(r'(?:The|The [\w -]+ remain and their) (?:visible|displayed|accessible) order is '
        r'([\w-]+(?:,\s*(?:and\s+)?[\w-]+|\s+and\s+[\w-]+)+)\.?', then, re.I)
    if not order or re.search(r'\b(?:if|unless|may|might|optionally)\b', then, re.I):
        return []
    ids = re.split(r',\s*(?:and\s+)?|\s+and\s+', order[1])
    if len(set(ids)) != len(ids):
        return []
    scopes = {(m[2].lower(), m[1]) for m in contract.PAIR.finditer(node.text)
        if m[2].lower() in _ORDER_SCOPES
        and re.search(r'\b(?:sorts?|orders?)\s+(?:the\s+)?$', node.text[:m.start()], re.I)}
    if len(scopes) != 1:
        return []
    scope = scopes.pop()
    descriptions = [node.text]
    for ref in refs:
        match = re.fullmatch(r'\\ref\[requirement\]\(([^)]+)\)', str(ref))
        if match and match[1] in tree.nodes:
            descriptions.append(tree.nodes[match[1]].text)
    if not refs and not _RECORD_TEMPLATE.search(node.text):
        descriptions.extend(_same_collection_records(node, tree, scope, ids))
    # Without a declared record role and name template the app may legally present the sequence differently.
    templates = {(m[1].lower(), m[2]) for text in descriptions for m in _RECORD_TEMPLATE.finditer(text)}
    if len(templates) != 1:
        return []
    role, template = templates.pop()
    parts = re.split(r'<[^<>]+>|\{[^{}]+\}', template)
    if len(parts) != 2 or not any(p.strip() for p in parts):
        return []
    return [{'scope': list(scope), 'recordRole': role, 'nameParts': parts, 'orderedIds': ids}]


def _remaining_row(then, description, steps):
    """A final surviving record identity can share a cell with annotations and still be individually locatable."""
    if (not re.search(r'\brows\b', description, re.I)
            or not re.search(r'\b(?:in (?:their |the )?(?:records|rows) are independently identifiable visible text'
                r'|independently identifiable visible text in (?:their |the )?(?:records|rows))\b', description, re.I)
            or re.search(r'\b(?:if|unless|optional\w*|either|may|might|or)\b', then, re.I)):
        return []
    match = re.search(r'(?:^|[.;]\s*|\band\s+)([\w-]+) remains visible\.?$', then, re.I)
    if not match:
        return []
    identity = match[1]
    given = ' '.join(str(v) for step in steps for k, v in requirements.step_items(step) if k == 'given')
    if (not any(c.isalpha() for c in identity) or not any(c in '_-' or c.isdigit() for c in identity)
            or not re.search(r'(?<![\w-])' + re.escape(identity) + r'(?![\w-])', given)
            or any(name == identity for name, _ in contract.PAIR.findall(description))):
        return []
    return [{'remainingRowText': identity}]


def _row_value(when, then, description):
    """A named row and the table's headers disambiguate a literal field value from surrounding prose."""
    match = re.fullmatch(r'([^;.!?]+?) (?:column headers|headers|columns) (?:appear|are visible|are displayed)'
        r'(?:, and|[.;])\s+([\w-]+) has ([\w-]+) ([\w-]+)\.?', then, re.I)
    if not match:
        return []
    headers, identity, value, field = match.groups()
    columns = re.split(r',\s*(?:and\s+)?|\s+and\s+', headers)
    columns = [column.strip('"“”') for column in columns]
    named_columns = set(QUOTED.findall(description))
    if (len(columns) < 2 or not set(columns) <= named_columns
            or field.casefold() not in {header.casefold() for header in columns}
            or not any(c.isdigit() for c in identity) or not any(c.isalpha() for c in identity)
            or not re.fullmatch(r'(?:Inspect|Examine|View) [^.;!?]*\b' + re.escape(identity) + r' row\.?', when, re.I)
            or value.casefold() in {'no', 'a', 'an', 'some', 'any', 'its', 'one', 'the', 'unchanged', 'unknown'}
            or not re.search(r'(?<!\w)' + re.escape(value) + r'(?!\w)', description)):
        return []
    return [{'columns': columns, 'rowId': identity, 'value': value}]


def _example_record(then, description, declared):
    """A named collection contains an explicit example of a record whose accessible name is specified."""
    match = re.fullmatch(r'(?:The )?([^,;.]+?) contains ([^,;.]+?) with [^;]+\.?', then)
    if not match or re.search(r'\b(?:if|unless|either|may|might|or|optional\w*)\b', then, re.I):
        return []
    area, identity = (s.strip('"“”') for s in match.groups())
    scopes = [(role, name) for name, role in declared if name == area and role in {'region', 'list', 'group', 'table'}]
    templates = set(re.findall(r'\brecords are (?:uniquely )?named ["“]([^"”\n]+)["”]', description, re.I))
    if len(scopes) != 1 or len(templates) != 1:
        return []
    parts = re.split(r'<[^<>]+>|\{[^{}]+\}', templates.pop())
    if len(parts) != 2 or not any(p.strip() for p in parts):
        return []
    # Read the role alternatives from a concrete example using this same naming pattern.
    name_pattern = re.escape(parts[0]) + r'[^"”\n]+' + re.escape(parts[1])
    alternatives = set()
    for roles in re.findall(r'["“]' + name_pattern + r'["”]\s*\(role=([a-z, -]+)\)', description):
        allowed = tuple(sorted(set(re.split(r',\s*(?:or\s+)?|\s+or\s+', roles))))
        if all(role in {'row', 'listitem', 'article', 'group', 'region', 'option', 'treeitem'} for role in allowed):
            alternatives.add(allowed)
    if len(alternatives) != 1:
        return []
    # Confirm the concrete member in the description of this exact collection, not an unrelated seed.
    member = r'\s+(?:with|contains|shows)\s+["“]?' + re.escape(identity) + r'["”]?(?=[,.;]|$)'
    if not any(m[1] == area and re.match(member, description[m.end():], re.I) for m in contract.PAIR.finditer(description)):
        return []
    return [{'scope': list(scopes[0]), 'recordName': parts[0] + identity + parts[1],
             'recordRoles': list(alternatives.pop())}]


def _table_headers(tree):
    """Several requirements may describe the same named table. Only reuse an unambiguous heading list."""
    tables = {}
    for node in tree.nodes.values():
        for match in re.finditer(r'["“]([^"”\n]+)["”] table has (?:column )?headers ([^.;\n]+)', node.text, re.I):
            headers = QUOTED.findall(match[2])
            remainder = QUOTED.sub('', match[2])
            if len(headers) >= 2 and not re.sub(r'[\s,]|\band\b', '', remainder, flags=re.I):
                tables.setdefault(match[1], set()).add(tuple(headers))
    return {name: list(next(iter(groups))) for name, groups in tables.items() if len(groups) == 1}


def _persisted_row(then, description, tables):
    match = re.search(r'(?:^|[.;]\s+)([\w-]+) is ([\w-]+) in ([^.;\n]+?) and remains \2 after reload\.?$', then)
    if not match:
        return []
    identity, value, area = match.groups()
    columns = tables.get(area.strip('"“”'))
    if (not columns or not any(c.isalpha() for c in identity) or not any(c.isdigit() for c in identity)
            or re.search(r'\b(?:if|unless|optional\w*|either|may|might|or)\b', then, re.I)
            or not re.search(r'\b(?:sets?|changes?) [^.;\n]{1,60}? to ' + re.escape(value) + r'(?![\w-])', description)):
        return []
    return [{'columns': columns, 'rowId': identity, 'value': value}]


def _visible_record_order(when, then, description, declared):
    """Only bind a complete sequence when the source gives the collection, record role and visible IDs."""
    record_roles = {role.lower() for role in re.findall(r'\beach (?:[\w-]+ ){0,3}(article|listitem|option) '
        r'(?:exposes|shows|displays) its [^.;\n]+? as independently identifiable visible text\b', description, re.I)}
    scopes = {(role, name) for name, role in declared if role in {'region', 'list', 'group', 'listbox'}}
    if len(record_roles) != 1 or len(scopes) != 1:
        return []
    role, name = scopes.pop()
    # "then" can separate identifiers as well as actions. Ignore it only inside an ID sequence.
    ident = r'(?=[\w-]*\d)(?=[\w-]*[^\W\d_])[\w-]+'
    seq = rf'{ident}(?: then {ident})+'
    state = re.sub(seq, 'IDS', then, flags=re.I)
    if LEAVES_STATE.search(state) or re.search(r'\b(?:if|unless|optional\w*|either|may|might|or)\b', state, re.I):
        return []
    collection = re.escape(name)
    direct = re.search(rf'(?:^|[.;]\s*)(?:The )?"?{collection}"? (?:shows|contains|displays) exactly '
        rf'({seq})(?=\s+by\b|, excluding\b|[.;]|$)', then, re.I)
    if direct:
        ids = re.split(' then ', direct[1], flags=re.I)
    else:
        # Two activations may have opposite orders. Only the final observation belongs after the test.
        toggle = re.fullmatch(rf'The first order is ({seq}); the second is ({seq}), retaining '
            r'(both|all) [\w-]+\.', then, re.I)
        if not toggle or not re.search(rf'\b(?:within|inside) (?:the )?"?{collection}"?(?=[,.;]|$)', when, re.I):
            return []
        ids = re.split(' then ', toggle[2], flags=re.I)
        if sorted(ids) != sorted(re.split(' then ', toggle[1], flags=re.I)) or (toggle[3].lower() == 'both' and len(ids) != 2):
            return []
    if len(ids) != len(set(ids)):
        return []
    return [{'scope': [role, name], 'recordRole': record_roles.pop(), 'visibleOrder': ids}]


def _contains_tokens(literal, fragment):
    """Allow abbreviated labels in a scenario only if its values occur in order in the quoted example."""
    tokens = WORDS.findall(literal.casefold())
    words = WORDS.findall(fragment.casefold())
    if [w for w in tokens if w[0].isdigit()] != [w for w in words if w[0].isdigit()]:
        return False
    remaining = iter(tokens)
    return all(word in remaining for word in words)


def _scoped_checks(then, declared, description):
    if value := DISPLAYED_VALUE.fullmatch(then):
        area, scope, name, role, literal = value.groups()
        identity = name.strip('"“”')
        if ((area, scope.lower()) in declared and (identity != name or (identity, role.lower()) in declared
                or any(c.isdigit() for c in identity))):
            return [{'scope': [scope.lower(), area], 'child': [role.lower(), identity],
                'displayed': literal.strip('"“”')}]
    # A role-qualified container can give one visible name to multiple distinct child roles.
    parent = None
    content = ''
    checks = []
    if match := PARENT.match(then):
        name, annotated, noun, content = match.groups()
        role = (annotated or noun).lower()
        if (name, role) not in declared:
            return []
        parent = [role, name]
        positive = content.partition(';')[0].rstrip('.')
        if re.search(r'\b(?:no|not|never|optional|either|or|may|might|unless|except|if|sometimes)\b', positive, re.I):
            return []
        if children := SHARED_NAME.match(positive):
            child_name, first, second = children.groups()
            checks.extend({'scope': parent, 'child': [CHILD_ROLES[r.lower()], child_name]}
                          for r in dict.fromkeys((first, second)))
        for clause in re.split(r',\s*(?:and\s+)?|\s+and\s+', positive):
            if child := NAMED_CHILD.fullmatch(clause):
                checks.append({'scope': parent, 'child': [CHILD_ROLES[child[1].lower()], child[2]]})
    # Resolve a named region from the observed heading, then match each summarized amount against
    # that requirement's quoted full examples. Ambiguous matches supply no assertion.
    heading = re.match(r'^"?([^":;\n]+?):"? heading is visible[;.]*\s+the region\b', then, re.I)
    if not parent and heading and (heading[1], 'region') in declared:
        parent = ['region', heading[1]]
        contents = re.search(r'\b(?:displays|shows|contains)\s+([^;]+)', then[heading.end():], re.I)
        content = contents[1] if contents else ''
    content = content.partition(';')[0]
    if not parent or not MONEY.search(content) or re.search(r'\b(?:not|either|or|may|might|if|except|unless)\b', content, re.I):
        return checks
    examples = set(s for s in QUOTED.findall(description) if MONEY.search(s))
    for fragment in re.split(r',\s+(?:and\s+)?|\s+and\s+', content):
        if not MONEY.search(fragment):
            continue
        matches = [s for s in examples if _contains_tokens(s, fragment)]
        if len(matches) == 1:
            checks.append({'scope': parent, 'text': matches[0]})
    return checks


def _repeated_choice(when, then, declared, description):
    action, outcome = REPEAT.fullmatch(when), EACH.fullmatch(then)
    if not action or not outcome:
        return []
    first, field, option, second = action.groups()
    title, expected_option, role, expected_field, selected = outcome.groups()
    if (field != expected_field or option != expected_option or (field, 'textbox') not in declared
            or (option, role) not in declared):
        return []
    if selected != option and not option.startswith(selected + ' (') and selected not in QUOTED.findall(description):
        return []  # The tail may describe another outcome after the value.
    heading = (title, 'heading') in declared or bool(re.search(
        r'\b(?:headed|heading(?: named)?)\s+["“]' + re.escape(title) + r'["”]', description, re.I))
    return [{'field': field, 'queries': [first.strip('"'), second.strip('"')], 'choice': [role, option],
             'label': title, 'heading': heading, 'selected': selected}]


def _messages(when, then, description, declared):
    """A message explicitly named in the expected result can disappear before reload or navigation."""
    quoted = set(QUOTED.findall(description))
    messages = []
    for clause in then.split(';'):
        if re.search(r'\b(?:unless|only if|only when|sometimes|optionally)\b', clause, re.I):
            continue
        match = APPEARS.match(clause.strip())
        if not match:
            continue
        literal = match[1] or match[2]
        if any(c in literal for c in '{}<>') or any(name == literal for name, _ in declared):
            # A named region can appear with an aria-label alone. A template needs its scenario data.
            continue
        introduced = r'\b(?:displays?|shows?|reads?|with)\s+' + re.escape(literal) + r'(?=\s|[,.;]|$)'
        if match[1] or literal in quoted or (len(literal.split()) >= 2 and re.search(introduced, description)):
            check = {'message': literal, 'exact': bool(match[1] or literal in quoted)}
            tail = clause.strip()[match.end():]
            if (re.match(r'\s+(?:in|on|under|within|inside|beside|next to|at|above|below)\b', tail, re.I)
                    or re.search(r'\b(?:both|twice|repeated|more than once)\b', tail, re.I)):
                check['allowRepeatedText'] = True
            messages.append(check)
    if len(messages) == 1:
        clicks = {name for name, role in declared if role == 'button' and not any(c in name for c in '{}<>') and re.search(
            r'\b(?:click|submit|activate)(?: the)?\s+["“]?' + re.escape(name) + r'(?![\w-])', when, re.I)}
        # With multiple actions, bind only a button explicitly said to display this particular message.
        if len(clicks) > 1:
            clicks = {m[1] for m in contract.PAIR.finditer(description) if m[1] in clicks and
                m[2].lower() == 'button' and re.match(r'\s+(?:displays?|shows?)\s+["“]?'
                    + re.escape(messages[0]['message']) + r'(?!\w)', description[m.end():], re.I)}
        if len(clicks) == 1:
            messages[0]['after'] = ['button', clicks.pop()]
    return messages


RELOAD_ACTION = re.compile(r'(?:^|[,;.]\s*|\b(?:and|then)\s+)reload'
    r'(?:\s+(?:the|this|that|current)\s+(?:(?:current|same)\s+)?(?:page|tab|homepage|view))?'
    r'(?=\s*(?:$|[,;.]|\b(?:and|then)\b))', re.I)


def requires_reload(steps):
    for step in steps:
        for key, text in requirements.step_items(step):
            if key != 'when':
                continue
            action = QUOTED.sub('LABEL', str(text))
            if (RELOAD_ACTION.search(action)
                    and not re.search(r"\b(?:if|unless|optional\w*|without|instead|never|not|or|may|can)\b", action, re.I)):
                return True
    return False


ACTION_TARGET = (r'^(?:click|tap|activate)\s+(?:on\s+)?(?:the\s+)?'
    r'(?P<target>"[^"\n]+"|“[^”\n]+”|[^,;\n]+?)\s+')
LANDMARK = r'(?P<landmark>navigation|toolbar|dialog|menu)'
CONTROL_ROLE = r'(?P<role>link|button|tab|menuitem)'
ACTION_END = r'(?=[.,;]|$|\s+(?:and|then)\b)'
ACTION_INSIDE = re.compile(ACTION_TARGET + CONTROL_ROLE + r'\s+(?:in|inside|within)\s+(?:the\s+)?'
    + LANDMARK + ACTION_END, re.I)
ACTION_COMPOUND = re.compile(ACTION_TARGET + LANDMARK + r'\s+' + CONTROL_ROLE + ACTION_END, re.I)


NAMED_ACTION = re.compile(r'(?:^|[,;]\s*|\b(?:and|then)\s+)(?:click|activate|tap)\s+(?:the\s+)?'
    r'([^,;.\n]+?)\s+(?:in|inside|within)\s+(?:the\s+)?([^,;.\n]+?)\.?$', re.I)


def _landmark_actions(steps, description, declared, owners):
    """A source action names both a control and its enclosing accessibility role."""
    checks = []
    for step in steps:
        when = next((str(v).strip() for k, v in requirements.step_items(step) if k == 'when'), '')
        if re.search(r'\b(?:if|unless|optional\w*|instead|or)\b', QUOTED.sub('LABEL', when), re.I):
            continue
        # The scenario can name a landmark declared in another requirement. Bind
        # the click only when this requirement also places that exact control there.
        named_action = NAMED_ACTION.search(when) if not re.search(r'\b(?:not|never|without)\b', when, re.I) else None
        if named_action:
            name, area = (part.strip('"“”') for part in named_action.groups())
            placement = (r'\s+(?:in|inside|within)\s+(?:the\s+)?["“]?' + re.escape(area)
                + r'["”]?(?=\s*(?:[.,;]|$)|\s+(?:to|and)\b)')
            roles = {m[2].lower() for m in contract.PAIR.finditer(description) if m[1] == name
                and re.fullmatch(CONTROL_ROLE, m[2], re.I) and re.match(placement, description[m.end():], re.I)}
            if len(roles) == 1 and len(owners.get(area, ())) == 1:
                check = {'actionScope': next(iter(owners[area])), 'scopeName': area, 'control': [roles.pop(), name]}
                if check not in checks:
                    checks.append(check)
        # Intermediate menus may disappear on navigation. The action and outcome must
        # both place the same entry there before we require evidence from that click.
        menu = re.search(r'\b(?:inspect|open|expand) (?:the |a )?menu,? (?:then |and )'
            r'(?:click|activate|select|choose) (?:the )?([^,;.]+)\.?$', when, re.I)
        if menu:
            name = menu[1].strip('"“”')
            then = next((str(v).strip() for k, v in requirements.step_items(step) if k == 'then'), '')
            described = r'^(?:The )?menu (?:offers|contains|lists|shows) (?:the )?["“]?' + re.escape(name) + r'["”]?(?=[.;,]|$)'
            if re.match(described, then, re.I) and not any(c in name for c in '{}<>'):
                check = {'actionScope': 'menu', 'entry': name}
                if check not in checks:
                    checks.append(check)
        action = ACTION_INSIDE.match(when) or ACTION_COMPOUND.match(when)
        if not action:
            continue
        name, role, owner = action['target'].strip('"“”'), action['role'].lower(), action['landmark'].lower()
        if (name, role) not in declared or any(c in name for c in '{}<>'):
            continue
        # "Menu button" can name an opener outside a menu. Require independent placement evidence.
        if action.re is ACTION_COMPOUND and not any(m[1] == name and m[2].lower() == role and re.match(
                r'\s+(?:in|inside|within)\s+(?:the\s+)?' + owner + r'\b',
                description[m.end():], re.I) for m in contract.PAIR.finditer(description)):
            continue
        check = {'actionScope': owner, 'control': [role, name]}
        if check not in checks:
            checks.append(check)
    return checks


HEADER_ACTION = re.compile(
    r'(?:^|[.;]\s+)each (?:(column|row) )?header (?:provides|contains|includes) (?:a|an) '
    r'(button|link) (?:with the accessible name|named) ["“]([^"”<>\n]*)'
    r'<(?:header (?:text|name)|column name|row name)>([^"”<>\n]*)["”]', re.I)


def _header_actions(node, tree, collections):
    """A per-header command in a single named table or grid on this requirement's path."""
    text = ' '.join(requirements.ui_passage(node.text.split('Seed prerequisites')[0]).split())
    matches = [m.groups() for m in HEADER_ACTION.finditer(text)
               if not re.search(r'\b(?:except|unless|only if|when|if)\b', re.split(r'[.;]', text[m.end():], 1)[0], re.I)]
    if not matches:
        return []
    owners = {pair for rid in tree.lineage(node.id) for pair in collections.get(rid, ())}
    if len(owners) != 1:
        return []
    owner, = owners
    return [{'headerOwner': list(owner), 'role': role.lower(), **({'headerKind': kind.lower()} if kind else {}),
             'prefix': prefix, 'suffix': suffix} for kind, role, prefix, suffix in matches
            if prefix.strip() or suffix.strip()]


def _given_columns(steps):
    for step in steps:
        given = next((str(v) for k, v in requirements.step_items(step) if k == 'given'), '')
        # A compact column list immediately followed by its rows distinguishes headings from data.
        match = re.search(r'\b(?:contains|has|with) ([\w-]+(?:/[\w-]+){1,15}) rows\b', given)
        if match:
            return match[1].split('/')
    return []


def _local_search(text):
    # Two independent source statements distinguish a field's owner from the scope of its results.
    names = set()
    clauses = [c for c in re.split(r'[.;!?\n]', requirements.ui_passage(text))
               if not re.search(r"\b(?:not|never|without|instead of|either|may|unless)\b|n't\b", c, re.I)]
    for clause in clauses:
        for match in re.finditer(r'\busing the ([\w-]+) (?:["“]([^"”\n]+)["”]|([A-Z][\w-]*)) '
                                 r'(?:search )?(?:box|field)\b', clause):
            names.add((match[1], match[2] or match[3]))
    if len(names) == 1:
        owner, name = names.pop()
        if any(re.search(r'\b(?:scoped|restricted) to the current ' + re.escape(owner) + r'\b', c, re.I) for c in clauses):
            return owner, name


def from_tree(tree):
    result = {}
    tables = _table_headers(tree)
    owners = {}
    collections = {}
    if any(HEADER_ACTION.search(' '.join(n.text.split())) for n in tree.nodes.values()):
        for pair in contract.index(tree).values():
            if pair['role'] in {'table', 'grid'} and not re.search(r'[<{]', pair['name']):
                collections.setdefault(pair['requirement'], set()).add((pair['role'], pair['name']))
    for node in tree.nodes.values():
        for name, role in contract.PAIR.findall(node.text):
            if role.lower() in {'navigation', 'region', 'toolbar', 'dialog', 'menu', 'form', 'group'}:
                owners.setdefault(name, set()).add(role.lower())
    for node in tree.nodes.values():
        declared = {(name, role.lower()) for name, role in contract.PAIR.findall(node.text)}
        header_actions = _header_actions(node, tree, collections) if node.scenarios and collections else []
        search = _local_search(node.text) if node.scenarios else None
        for scenario in node.scenarios:
            steps = scenario.get('steps') or []
            if not steps or not scenario.get('id'):
                continue
            step = {k: ' '.join(str(v).split()) for k, v in requirements.step_items(steps[-1]) if k in ('when', 'then')}
            when, then = step.get('when', ''), step.get('then', '')
            checks = _messages(when, then, node.text, declared) if len(steps) == 1 else []
            checks.extend(_landmark_actions(steps, node.text, declared, owners))
            if search and not re.search(r"\b(?:never|not|without|global|site-wide|unless|instead)\b|n't\b", when, re.I):
                owner, name = search
                query = re.search(r'\bsearches for [`"“]([^`"”\n]+)[`"”]|\benters [`"“]([^`"”\n]+)[`"”] in the '
                                  + re.escape(owner + ' ' + name) + r' (?:box|field)\b', when)
                if query:
                    checks.append({'searchOwner': owner, 'field': name, 'query': query[1] or query[2]})
            for action in header_actions:
                columns = tables.get(action['headerOwner'][1]) or _given_columns(steps)
                checks.append(dict(action, **({'columnNames': columns} if columns and action.get('headerKind') != 'row' else {})))
            checks.extend(_visible_record_order(when, then, node.text, declared))
            if then and not LEAVES_STATE.search(then):
                checks.extend(_scoped_checks(then, declared, node.text) or _repeated_choice(when, then, declared, node.text))
                checks.extend(_result_rows(then, node.text))
                checks.extend(_row_value(when, then, node.text))
                checks.extend(_example_record(then, node.text, declared))
                checks.extend(_remaining_row(then, node.text, steps))
                checks.extend(_ordered_records(then, steps[-1].get('references') or [], node, tree))
            if requires_reload(steps):
                checks.append({'reload': True})
                checks.extend(_persisted_row(then, node.text, tables))
            if checks:
                result[scenario['id']] = checks
    return result


def instructions(checks):
    if not checks:
        return ''
    placement = (' An actionScope is the enclosing accessibility role. A scopeName selects that exact '
        'landmark. Locate it first and click its child, even when another landmark offers the same action.'
        if any(c.get('actionScope') for group in checks.values() for c in group) else '')
    if any(c.get('headerOwner') for group in checks.values() for c in group):
        placement += (' A headerOwner identifies the table or grid whose individual headers provide these '
                      'actions. Use the actual header value between prefix and suffix and act within that collection.')
    if any(c.get('searchOwner') for group in checks.values() for c in group):
        placement += (' A searchOwner identifies the active record. Open it first. Use the exact field label '
                      'on that page. Scope the locator to a landmark only when the source specifies one. '
                      'Check that the requested results belong to the active record.')
    return ('\nAdditional browser checks derived from the listed scenarios. Apply each at the step and '
            'within the scope described by its source.' + placement + '\n' + json.dumps(checks, ensure_ascii=False))
