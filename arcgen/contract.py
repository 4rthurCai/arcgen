"""Deterministic requirement role/name extraction and conservative JSX evidence checking."""

import json
import posixpath
import re
from pathlib import Path

from arcgen import checks, lint, seeds, vision, web_profile
from arcgen.requirements import EXCERPT, prose_texts as _texts, source_texts, step_items, unambiguous_step, ui_passage

PAIR = re.compile(r'["\u201c]([^"\u201d\n]+)["\u201d]\s*[\(\uff08]\s*role\s*=\s*([a-z][a-z0-9-]*)\s*[\)\uff09]', re.I)
EXAMPLES = {
    "button": '<button>NAME</button> (even when it navigates)',
    "link": '<Link to="...">NAME</Link>',
    "region": '<section aria-label="NAME">',
    "textbox": '<input/textarea aria-label="NAME"> or an associated label',
    "searchbox": '<input type="search" aria-label="NAME"> or an associated label on that input',
    "dialog": '<div role="dialog" aria-label="NAME">',
    "checkbox": '<input type="checkbox"> with associated label NAME',
    "combobox": 'label the field NAME. Use ChoiceField for an in-page option picker, input[role=combobox] for editable '
                'suggestions, and a select for native pickers or plain single stored values without other interaction requirements.',
    "status": '<div role="status" aria-label="NAME">specified result or value and its offered actions</div>',
    "alert": '<div role="alert" aria-label="NAME">NAME</div>',
    "group": '<div role="group" aria-label="NAME">',
    "navigation": '<nav aria-label="NAME">',
}


STATE = re.compile(r'\b(current|pressed|expanded|selected|checked)=(true|false|page|step|location|date|time|mixed)\b', re.I)
NAME_SLOT = re.compile(r'<[\w -]+>|\{[\w -]+\}')
ITEM_ROLES = {"region", "row", "listitem", "article"}


# Accessible names can be declared in prose as well as with an explicit role.
NAMED_REGIONS = re.compile(r"([^.;:\n]*?)\b(?:is a|are) named regions?\b(?: ([A-Z][\w-]*(?: [A-Z][\w-]*)*))?")
NAMED_STATUS = re.compile(r"([^.;:\n]*?)\bis a named status\b")
NAMED_AMOUNTS = re.compile(r"\bnamed ([A-Z][^.;:\n]*?) amounts\b")
# Where a passage speaks of amounts, "Cart summary exposes Items subtotal, Shipping, Total" names amounts too.
EXPOSES = re.compile(r"\bexposes? ([A-Z][^.;:\n]*)")
# "Category description region", "My Recent Drafts region", "numeric Product count status". A plain "X status"
# is usually a state value ("Delivered status"), so a suffixed status counts only when the source calls it numeric.
SUFFIXED = re.compile(r"(?<![\w\"])(numeric )?([A-Z][\w-]*(?: [A-Za-z][\w-]*){0,3}) (region|status)\b(?!=)")
# Words that make "X ... region" a clause, not a name ("Answers is a named region", "Hide fares closes that region").
STOP = {"is", "are", "a", "an", "the", "that", "this", "these", "those", "named", "contains", "closes", "opens",
    "shows", "displays", "exposes", "has", "have", "with", "and", "or", "of", "to", "in", "on", "for", "its", "their",
    "each", "every", "becomes", "remains", "returns", "updates", "lists", "keeps"}
LEADING = re.compile(r"^(?:The|A|An|Its|Each|Every|Their|This|That|Both|Any|All)\s+")
AMOUNT_NOTE = ("named amount: the region holds only the number and currency marker, "
    "e.g. <div role=\"region\" aria-label=\"NAME\">$24.00</div>, on every page that shows it")
REGION_NOTE = "the source calls this a named region: <section aria-label=\"NAME\"> holding what the source lists for it"
NUMERIC_NOTE = "numeric status: use the specified display format, otherwise the number alone"


def _listed(phrase: str) -> list[str]:
    """Names in "A, b c D and E": each item from its first capital ("checkout steps Payment" names Payment)."""
    names = []
    for item in re.split(r",| and ", re.sub(r"\b(?:when|if|for|in|with)\b.*", "", phrase)):
        item = re.sub(r"^.*\b[a-z][\w-]* (?=[A-Z])", "", item.strip())
        found = re.search(r"\b[A-Z].*", item)
        if found:
            name = LEADING.sub("", found.group(0).strip())
            if name[:1].isupper() and not re.search(r"[<{]", name):
                names.append(name)
    return names


def prose_pairs(text: str) -> list[tuple[str, str, str]]:
    """(name, role, note) for regions, amounts and statuses declared in prose."""
    found = []
    for subject, after in NAMED_REGIONS.findall(text):
        found += [(name, "region", REGION_NOTE) for name in ([after] if after else _listed(subject))]
    for subject in NAMED_STATUS.findall(text):
        found += [(name, "status", "the source calls this a named status") for name in _listed(subject)[-1:]]
    for phrase in NAMED_AMOUNTS.findall(text):
        found += [(name, "region", AMOUNT_NOTE) for name in _listed(phrase)]
    if re.search(r"\bamounts?\b", text):
        for phrase in EXPOSES.findall(text):
            if not phrase.startswith("named "):
                found += [(name, "region", AMOUNT_NOTE) for name in _listed(phrase)]
    for numeric, name, role in SUFFIXED.findall(PAIR.sub(" ", text)):
        name = LEADING.sub("", name)
        if role == "status" and not numeric:
            continue
        if (name[:1].isupper() and not LEADING.match(name + " ") and not re.search(r"[<{]", name)
                and not STOP.intersection(name.lower().split()[1:])):
            found.append((name, role, NUMERIC_NOTE if numeric else REGION_NOTE if role == "region" else
                "the source names this status; aria-label=\"NAME\""))
    return found


_NAME_DECLARATION = (r'(?:\s+role)?'
    r'(?:,?\s+(?:with|has|have)\s+(?:the |an? )?accessible names?|\s+(?:(?:is|are)\s+)?(?:named|labelled|labeled))'
    r'\s+["“]([^"”\n]+)["”]')
_CONTROL_ROLES = (r'text\s*box(?:es)?|combo\s*box(?:es)?|menu\s*items?|gridcells?|grids?|buttons?|'
                  r'dialogs?|links?|tabs?|regions?|toolbars?|headings?|checkbox(?:es)?')
_NAMING = re.compile(r'\b(?P<role>' + _CONTROL_ROLES + ')' + _NAME_DECLARATION, re.I)
_NAMED_SEARCH = re.compile(r'\b(?P<role>search\s*box(?:es)?)' + _NAME_DECLARATION, re.I)
_ROLE_AND_NAME = re.compile(r'\b(?P<role>' + _CONTROL_ROLES + r'|search\s*box(?:es)?)\s+role\s+and\s+'
                            r'(?:the |an? )?accessible name\s+["“]([^"”\n]+)["”]', re.I)
_NAMED_TABLE = re.compile(r'\b(?P<role>tables?)' + _NAME_DECLARATION, re.I)
_NAMED_OPTION = re.compile(r'\b(?P<role>options?)' + _NAME_DECLARATION, re.I)
_NEXT_NAME = re.compile(r'(?:\s*,\s*(?:and\s+)?|\s+and\s+)["“]([^"”\n]+)["”]', re.I)
_QUOTED_NOUN = re.compile(
    r'\b(?:a|an|the|one)\s+(?:(?:visible|unique|exact)\s+)*'
    r'(?:"([^"\n]+)"|“([^”\n]+)”|`([^`\n]+)`)\s+'
    r'(button|link|tab|check[ ]?box|text[ ]?box|combo[ ]?box|dialog|region|toolbar|heading|menu[ ]?item|option)\b', re.I)
_NEGATIVE = re.compile(r"\b(?:no|never|not|without|neither|instead of)\b|n't\b", re.I)
_NEGATIVE_AFTER = re.compile(
    r"\s+(?:or\b|(?:(?:is|must|should|does|shall)\s+)?(?:not|never)\b"
    r"|(?:isn't|mustn't|shouldn't|doesn't)\b|(?:(?:must be|should be|shall be|is)\s+)?(?:absent|hidden)\b)", re.I)

_LABEL = r'(?:"[^"\n]+"|“[^”\n]+”)'
_CONTROL_LIST = re.compile(r'(?P<labels>' + _LABEL + r'(?:\s*,\s*' + _LABEL + r')*'
    r'\s*,?\s+and\s+' + _LABEL + r')\s+(?P<role>tabs|buttons|links|options|checkboxes)\b', re.I)
_UNCERTAIN = re.compile(r'\b(?:if|unless|either|or|may|might|could|optional(?:ly)?|hides?|omits?|excludes?)\b', re.I)
_OPTION_QUALIFIER = re.compile(
    r'\s+(?:may|might|could)\b|\s+(?:is|are|remain|must|should|shall)(?:\s+(?:be|remain))?\s+'
    r'(?:hidden|absent|omitted|excluded|optional|(?:a|an)\s+(?:button|link|checkbox|radio|menuitem|menu item))\b', re.I)


def confirmed_list_controls(node):
    """A named list in prose, corroborated by a singular action in the same requirement."""
    text = ui_passage(node.text)
    if not _CONTROL_LIST.search(text):
        return
    actions = set()
    for scenario in node.scenarios:
        for step in scenario.get('steps') or []:
            for key, when in step_items(step):
                if key == 'when' and isinstance(when, str) and not _UNCERTAIN.search(when):
                    actions.update(quoted_before_role(when, action=r'(?:click|select|activate|check|open)s?'))
    for clause in re.split(r'[.;!?\n]', text):
        if _NEGATIVE.search(clause) or _UNCERTAIN.search(clause):
            continue
        for match in _CONTROL_LIST.finditer(clause):
            if re.match(r'\s+(?:(?:are|remain)\s+)?(?:hidden|absent|omitted|excluded)\b', clause[match.end():], re.I):
                continue
            plural = match['role'].lower()
            role = 'checkbox' if plural == 'checkboxes' else plural[:-1]
            for quoted in re.findall(_LABEL, match['labels']):
                pair = quoted[1:-1], role
                if pair in actions:
                    yield pair


def quoted_controls(text, pattern=_NAMING, *, conservative=False):
    """Positive declarations with an explicit role and quoted accessible name."""
    for match in pattern.finditer(text):
        clause = re.split(r'[.;!?\n]', text[:match.start()])[-1]
        if (_NEGATIVE.search(clause)
                or re.search(r'\bor\s+(?:(?:a|an|the)\s+)?$', clause, re.I)):
            continue
        role = re.sub(r'\s+', '', match['role'].lower())
        plural = role.endswith('s')
        role = role.removesuffix('es') if role.endswith('boxes') else role.removesuffix('s')
        names = [match[2]]
        end = match.end()
        while plural and (item := _NEXT_NAME.match(text, end)):
            names.append(item[1])
            end = item.end()
        if conservative and (_UNCERTAIN.search(clause) or _NEGATIVE_AFTER.match(text[end:])
                or _OPTION_QUALIFIER.match(text[end:])):
            continue
        for name in names:
            yield name, role


def quoted_before_role(text, *, clicked=False, action=None):
    """Read a quoted label modifying a singular control, e.g. the "Tools" link."""
    for match in _QUOTED_NOUN.finditer(text):
        before = re.split(r'[.;!?\n]|\bbut\b', text[:match.start()], flags=re.I)[-1]
        # A negated precondition can still require a visible control in its consequent.
        before = re.sub(r'^\s*(?:when|if|unless|while)\b[^,]*,', '', before, flags=re.I)
        if clicked and not re.search(r'\bclicks?\s+$', before, re.I):
            continue
        if action and not re.search(r'\b' + action + r'\s+$', before, re.I):
            continue
        after = text[match.end():]
        if (_NEGATIVE.search(before) or re.search(r'\bor\s*$', before, re.I)
                or re.search(r'\b(?:omit|exclude|hide|remove)s?\s*$', before, re.I)):
            continue
        if _NEGATIVE_AFTER.match(after):
            continue
        yield next(name for name in match.groups()[:3] if name is not None), match[4].lower().replace(' ', '')


def clicked_roles(scenarios):
    """A click on an explicitly named control in one source step."""
    result = {}
    for scenario in scenarios:
        for raw in scenario.get('steps') or []:
            step = {key: seeds.prose_view(str(value))[0] if key == 'given' else str(value)
                    for key, value in unambiguous_step(raw).items()}
            when = step.get('when', '')
            if not step.get('id') or 'click' not in when.lower() or re.search(
                    r'\b(?:if|unless|while|either|or|can|could|may|might|optional(?:ly)?)\b|\brole\s*=', when, re.I):
                continue
            clauses = [step.get(kind, '') for kind in ('given', 'when', 'then')]
            pairs = {pair for clause in clauses for pair in quoted_before_role(clause)}
            pairs.update(pair for clause in clauses for pair in quoted_controls(clause))
            pairs.update((name, role.lower()) for clause in clauses for name, role in PAIR.findall(clause))
            roles = {name: role for name, role in quoted_before_role(when, clicked=True)
                     if sum(n == name for n, _ in pairs) == 1}
            if roles:
                result.setdefault(scenario['id'], {})[step['id']] = roles
    return result


def named_tables(text):
    for clause in re.split(r'[.;!?\n]', text):
        if not (_NEGATIVE.search(clause) or re.search(r'\b(?:absent|hidden|optional|may|might|either|unless|if)\b', clause, re.I)):
            yield from quoted_controls(clause, _NAMED_TABLE)


def additional_named_controls(text):
    yield from quoted_controls(text, _NAMED_SEARCH)
    yield from quoted_controls(text, _ROLE_AND_NAME)


def extract(tree) -> list[dict]:
    pairs = []
    for rid, node in tree.nodes.items():
        texts = _texts(node)
        for text in texts:
            pairs += [{"requirement": rid, "name": name, "role": role.lower()}
                for name, role in PAIR.findall(text)]
    declared = {(pair["name"], pair["role"]) for pair in pairs}
    for rid, node in tree.nodes.items():
        for text in _texts(node):
            for name, role, note in prose_pairs(text):
                if (name, role) not in declared:
                    declared.add((name, role))
                    pairs.append({"requirement": rid, "name": name, "role": role, "note": note})
    # Append after older spellings to preserve all existing source IDs.
    for parse in (quoted_controls, quoted_before_role, named_tables, additional_named_controls):
        for rid, node in tree.nodes.items():
            for name, role in parse(ui_passage(node.text)):
                if (name, role) not in declared:
                    declared.add((name, role))
                    pairs.append({"requirement": rid, "name": name, "role": role, "prose_control": True})
    scoped = {(p["requirement"], p["name"], p["role"]) for p in pairs}
    for rid, node in tree.nodes.items():
        for name, role in confirmed_list_controls(node):
            if (rid, name, role) not in scoped:
                scoped.add((rid, name, role))
                pairs.append({"requirement": rid, "name": name, "role": role, "prose_control": True})
    # Keep older declarations and IDs in place, including confirmed lists.
    for rid, node in tree.nodes.items():
        text = ui_passage(node.text)
        for name, role in quoted_controls(text, _NAMED_OPTION, conservative=True):
            if (rid, name, role) not in scoped:
                scoped.add((rid, name, role))
                pairs.append({"requirement": rid, "name": name, "role": role, "prose_control": True})
    return pairs


def state_values(tree) -> dict[str, list[str]]:
    """ARIA state values the source names: Keep says current=true, StackOverflow current=page."""
    found = {}
    for node in tree.nodes.values():
        for text in _texts(node):
            for attribute, value in STATE.findall(text):
                found.setdefault(attribute.lower(), set()).add(value.lower())
    return {attribute: sorted(values) for attribute, values in sorted(found.items())}


def shared_items(tree) -> list[dict]:
    """Repeated items named only by a placeholder ("{title}"(role=region)) look the same in every list."""
    return [pair for pair in index(tree).values()
        if pair["role"] in ITEM_ROLES and re.fullmatch(r"\{[^{}]+\}", pair["name"])]


def record_region_actions(tree):
    """Declared actions in requirements that identify each record by a region name template."""
    texts = [node.text for node in tree.nodes.values()]
    pairs = [PAIR.findall(text) for text in texts]
    templates = {name for declarations in pairs for name, role in declarations if role.lower() == 'region'}
    records = []
    for name in sorted(templates):
        parts = NAME_SLOT.split(name)
        if len(parts) != 2 or not any(part.strip() for part in parts):
            continue
        declaration = re.compile(r'\b(?:each|every) [\w-]+ is a region named\s+["“]?' + re.escape(name)
                                 + r'(?=["”,.;:\n]|$)', re.I)
        actions = {(role.lower(), label) for text, declarations in zip(texts, pairs) if declaration.search(text)
                   for label, role in declarations if role.lower() in {'button', 'link'}}
        if actions:
            records.append([*parts, sorted(actions)])
    return records


def repeated_text_fragments(tree):
    """A source can name every occurrence of the same matched text inside a record."""
    patterns = set()
    for node in tree.nodes.values():
        for pair in PAIR.finditer(node.text):
            if (pair[2].lower() != 'region'
                    or not re.search(r'\b(?:each|every) matching (?:fragment|substring|occurrence) '
                        r'(?:appears|is (?:shown|displayed)) as\s*$', node.text[:pair.start()], re.I)
                    or not re.match(r'\s+(?:within|inside) (?:its|the) [\w -]+,\s*'
                        r'(?:displays?|shows?) only the match(?:ing|ed) text\b', node.text[pair.end():], re.I)):
                continue
            parts = re.split(r'\{[\w-]+\}', pair[1])
            if len(parts) == 2 and any(s.strip() for s in parts):
                insensitive = bool(re.search(r'\bcase[- ]insensitive(?:ly)?\b', node.text, re.I))
                patterns.add((*parts, insensitive))
    return sorted(patterns)


def shared_context(tree) -> str:
    states = state_values(tree)
    lines = [f'- aria-{attribute}: use exactly {" or ".join(json.dumps(v) for v in values)} as the source says'
        for attribute, values in states.items()]
    if any(EXCERPT.search(text) for node in tree.nodes.values() for text in _texts(node)):
        lines.append('- Follow stated excerpt lengths and formats. Otherwise keep the first paragraph intact. '
                     'Use CSS line clamping for a compact preview.')
    lines += [f'- {json.dumps(p["name"])}(role={p["role"]}) from {p["requirement"]}: EVERY module that lists these '
        'items (active, archived, trash, search, filtered lists) renders each one with this role and name '
        '(region: <section aria-label={item.title}>), with that item\'s content and controls inside.'
        for p in shared_items(tree)]
    return "\n".join(lines) or "(none)"


def _status_notes(tree):
    """Connect a numeric declaration to a sibling's display template without conflating unrelated pages."""
    numeric, formats, notes = {}, {}, {}
    for rid, node in tree.nodes.items():
        for match in PAIR.finditer(node.text):
            if match[2].lower() != 'status':
                continue
            name = match[1]
            tail = node.text[match.end():match.end() + 200]
            if re.search(r'\bnumeric\s+$', node.text[max(0, match.start() - 16):match.start()], re.I):
                numeric[rid, name] = (node.parent, name)
            display = re.match(r'\s+(?:displays|shows|reads)\s+([^.;!?\n]{1,150})(?=[.;!?\n]|$)', tail, re.I)
            if display and NAME_SLOT.search(display[1]):
                template = display[1].strip()
                if (template[0], template[-1]) in {('"', '"'), ('“', '”')}:
                    template = template[1:-1]
                formats.setdefault((node.parent, name), {}).setdefault(template, rid)
            if re.match(r'\s+confirmation\b', tail, re.I):
                notes[rid, name] = {'note': 'Check the visible confirmation after the action; the name identifies the status.'}
    for key, scope in numeric.items():
        variants = formats.get(scope, {})
        if len(variants) == 1:
            template, rid = next(iter(variants.items()))
            notes[key] = {'format_requirement': rid, 'display_format': template,
                'note': f'Compare the display format in {rid} for this view: {template}'}
    return notes


def index(tree) -> dict[str, dict]:
    """Stable per-requirement IDs let the spec bind source obligations without rewriting them."""
    result, seen, numbers = {}, set(), {}
    status_notes = _status_notes(tree)
    for pair in extract(tree):
        key = (pair["requirement"], pair["name"], pair["role"])
        if key in seen:
            continue
        seen.add(key)
        rid = pair["requirement"]
        numbers[rid] = numbers.get(rid, 0) + 1
        cid = f"{rid}:{numbers[rid]}"
        result[cid] = {"id": cid, **pair}
        if pair['role'] == 'status':
            result[cid].update(status_notes.get((rid, pair['name']), {}))
    return result


def for_module(tree, module) -> list[dict]:
    assigned = set(module.get("requirements") or [])
    ancestors = {rid for child in assigned if child in tree.nodes for rid in tree.lineage(child)}
    seen, result = set(), []
    for pair in index(tree).values():
        rid = pair["requirement"]
        if rid not in ancestors and not assigned.intersection(tree.lineage(rid)):
            continue
        key = (rid, pair["name"], pair["role"])
        if key not in seen:
            result.append(pair)
            seen.add(key)
    return result


def checklist(tree, module, pairs=None, *, compact=False) -> str:
    pairs = for_module(tree, module) if pairs is None else pairs
    row = '{id} {role} {name}' if compact else '- {id}: {name} (role={role})'
    lines = [row.format(id=p['id'], role=p['role'], name=json.dumps(p['name'], ensure_ascii=False))
        + (f" - {p['note']}" if p.get('note') else "") for p in pairs]
    roles = sorted({p["role"] for p in pairs})
    lines += [f"  {role}: {EXAMPLES.get(role, 'explicit role with accessible name NAME')}" for role in roles]
    return "\n".join(lines) or "(no explicit role annotations in the source)"


def binding_problems(spec, tree) -> list[str]:
    """Validate page/owner bindings; the model interprets location, never invents the pair."""
    pairs = index(tree)
    from arcgen.page_contract import equivalent_ids
    owners = {m['id']: equivalent_ids(tree, m) for m in spec['modules']}
    layout = next((m["id"] for m in spec["modules"] if m.get("layout")), None)
    problems, bound = [], set()
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            bindings = page.get("ui", {})
            if not isinstance(bindings, dict):
                problems.append(f"{page['component']}.ui must map contract IDs to owning module IDs")
                continue
            for cid, owner in bindings.items():
                if cid not in pairs:
                    problems.append(f"{page['component']}.ui has unknown contract {cid!r}")
                    continue
                bound.add(cid)
                if not isinstance(owner, str) or (owner != layout and cid not in owners.get(owner, set())):
                    problems.append(f"{page['component']}: {cid} does not belong to owner {owner!r}")
                    continue
                if owner in {module['id'], layout}:
                    continue
                widgets = [w for w in page.get("widgets") or [] if isinstance(w, dict)
                    and w.get("module") == owner]
                if not any(cid in equivalent_ids(tree, w) for w in widgets):
                    problems.append(f"{page['component']}: {cid} needs a widget owned by {owner} on this page")
    # Earlier saved specs predate the additional prose vocabulary. Validate an
    # explicit binding when supplied, but do not invalidate their original pages.
    missing = sorted(cid for cid, p in pairs.items() if cid not in bound and not p.get('prose_control'))
    if missing:
        problems.append("UI contracts not bound to any page: " + ", ".join(missing))
    return problems


def page_scope(page, evidence, include_layout=True):
    """A page and its rendered import graph only; sibling pages never satisfy its controls."""
    paths = {f"frontend/src/pages/{page['component']}.tsx"}
    if include_layout:
        paths.add("frontend/src/components/Layout.tsx")
    while True:
        added = set()
        for item in evidence:
            imported = item.get("import_path") or ""
            if item["file"] in paths and imported.startswith("."):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(item["file"]), imported))
                added.update({target, target + ".tsx", target + "/index.tsx"})
        if added.issubset(paths):
            return [item for item in evidence if item["file"] in paths]
        paths.update(added)


def _status(pair, scope):
    matching = [item for item in scope if pair["name"] in item.get("names", [])]
    if any(item.get("role") == pair["role"] for item in matching):
        return "present", matching
    # Custom components can forward children or label props to semantic DOM controls.
    if any(pair['name'] in item.get('wrapper_labels', ()) for item in scope):
        return "unverified", matching
    dynamic = any(item.get("role") == pair["role"] and item.get("dynamic") for item in scope)
    supplied = any(pair["name"] in item.get("prop_names", [])
                   or (pair["role"] == "option" and pair["name"] in item.get("option_labels", ())) for item in scope)
    if dynamic and ("{" in pair["name"] or supplied):
        return "unverified", matching
    return ("wrong_role" if matching else "missing"), matching


def evaluate(spec, tree, evidence: list[dict]) -> dict:
    """Bindings are page-specific static evidence, not proof of runtime states or reachability."""
    pairs = index(tree)
    records, grouped, mounts = [], {}, []
    seed_names = {str(value) for seed in spec.get('seed', []) for row in seed.get('rows', [])
        for key, value in row.items() if key in {'name', 'title', 'label'} and isinstance(value, str)}
    binding_errors = binding_problems(spec, tree)
    for module in spec["modules"]:
        for page in module.get("pages") or []:
            scope = page_scope(page, evidence)
            bindings = page.get("ui", {})
            for cid, owner in (bindings.items() if isinstance(bindings, dict) else []):
                if cid not in pairs or not isinstance(owner, str):
                    continue
                pair = pairs[cid]
                status, matching = _status(pair, scope)
                if status == 'missing' and pair['name'] in seed_names and any(
                        item.get('role') == pair['role'] and item.get('dynamic') for item in scope):
                    status = 'unverified'  # The browser must resolve a seed-backed name, not the source linter.
                records.append({**pair, "module": owner, "page": page['component'],
                    "route": page.get('route'), "status": status})
                if status in {"missing", "wrong_role"}:
                    found = ", ".join(f"{x['file']}:{x.get('line', '?')} <{x.get('tag')}> role={x.get('role')}"
                        for x in matching[:4]) or "no matching accessible name on this page or its rendered components"
                    grouped.setdefault(owner, []).append(
                        f"{cid} on {page['component']} ({page.get('route')}): {status}: "
                        f"{json.dumps(pair['name'])} must have role={pair['role']}; {found}. "
                        "Implement it in your UI on THIS page, not a sibling page or hidden dummy control.")
            # Widget mounting excludes Layout and follows wrapper components too.
            rendered = {item['file'] for item in page_scope(page, evidence, include_layout=False)}
            for widget in page.get("widgets") or []:
                path = f"frontend/src/components/{widget['module']}/{widget['component']}.tsx"
                # Effect-only widgets have no JSX evidence of their own; inspect rendered imports.
                present = any(posixpath.normpath(posixpath.join(posixpath.dirname(item['file']),
                    item.get('import_path') or '')).removesuffix('.tsx') == path.removesuffix('.tsx')
                    for item in evidence if item['file'] in rendered and item.get('import_path'))
                mounts.append({"page": page["component"], "widget": widget["component"], "present": present})
                if not present:
                    grouped.setdefault(module["id"], []).append(
                        f"{page['component']}: import ../components/{widget['module']}/{widget['component']} "
                        f"and render <{widget['component']} />. Its owner is {widget['module']}; do not duplicate its UI.")
    bound = {p['id'] for p in records}
    return {"counts": {"pairs": len(records), **{name: sum(p['status'] == name for p in records)
        for name in ("present", "missing", "wrong_role", "unverified")},
        "unmapped": len(set(pairs) - bound), "missing_widgets": sum(not m["present"] for m in mounts)},
        "extracted_pairs": len(extract(tree)), "pairs": records, "widgets": mounts, "problems": grouped,
        "binding_errors": binding_errors, "checker_error": None}


def evaluate_free(tree, evidence: list[dict]) -> dict:
    """Without a spec there are no pages to bind: each declared pair is looked up anywhere in the app's JSX."""
    problems, counts, statuses = [], dict.fromkeys(("present", "missing", "wrong_role", "unverified"), 0), {}
    pairs = index(tree).values()
    shapes = {(item.get('role'), prefix, suffix) for item in evidence
        for prefix, suffix in item.get('name_templates', ())}
    templates = {}
    for pair in pairs:
        parts = tuple(NAME_SLOT.split(pair['name']))
        if len(parts) == 2 and (pair['role'], *parts) in shapes:
            templates.setdefault((pair['requirement'], pair['role']), set()).add(parts)
    for pair in pairs:
        status, matching = _status(pair, evidence)
        scope = (pair['requirement'], pair['role'])
        if status == 'missing' and scope in templates:
            name = pair['name']
            parts = tuple(NAME_SLOT.split(name))
            if parts in templates[scope] or (len(parts) == 1 and any(
                name.startswith(prefix) and name.endswith(suffix) and len(name) > len(prefix) + len(suffix)
                for prefix, suffix in templates[scope]
            )):
                status = 'unverified'
        counts[status] += 1
        statuses[pair["id"]] = status
        if status in {"missing", "wrong_role"}:
            found = ", ".join(f"{x['file']}:{x.get('line', '?')} <{x.get('tag')}> role={x.get('role')}"
                for x in matching[:4]) or "no statically resolved JSX name"
            placement = declared_in(tree, pair)
            problems.append(f"{pair['id']}: {status}: {json.dumps(pair['name'], ensure_ascii=False)} must have "
                f"role={pair['role']}; {found}."
                + (f" Source excerpt: {placement}" if placement else ""))
    return {"counts": counts, "problems": {"app": problems} if problems else {}, "statuses": statuses,
        "checker_error": None}


def declared_in(tree, pair: dict, width: int = 120) -> str:
    """The source passage around the pair's declaration, which says where the name belongs."""
    name = pair['name']
    quoted = (json.dumps(name, ensure_ascii=False), f'“{name}”', f'`{name}`')
    node = tree.nodes[pair['requirement']]
    for text, original in zip(_texts(node, preserve_offsets=True), source_texts(node)):
        start = min((offset for literal in quoted if (offset := text.find(literal)) >= 0), default=-1)
        if start >= 0:
            return " ".join(original[max(0, start - width):start + len(pair["name"]) + width].split())
    return ""


def title_problems(tree, descriptions, evidence):
    """Review an existing literal h1 only when the link, destination reference and region agree."""
    issues = []
    declared_headings = {p['name'] for p in extract(tree) if p['role'] == 'heading'}
    headings = [e for e in evidence if e.get('role') == 'heading']
    for node in tree.nodes.values():
        pairs = list(PAIR.finditer(node.text))
        if any(m[2].lower() == 'heading' for m in pairs):
            continue
        for link, region in zip(pairs, pairs[1:]):
            if (link[2].lower(), region[2].lower()) != ('link', 'region') or region[1] in declared_headings or link[1] == region[1]:
                continue
            if not re.fullmatch(r'\s+(?:on (?:the|this) page\s+)?(?:displays?|shows?|opens?)\s+(?:the\s+)?',
                    node.text[link.end():region.start()], re.I):
                continue
            refs = [image['reference'] for image in node.images
                if str(image.get('page', '')).casefold() == link[1].casefold()
                and (descriptions.get(image['reference']) or {}).get('page_heading') == link[1]]
            if not refs:
                continue
            for item in headings:
                if (item.get('tag') == 'h1' and not item.get('dynamic') and region[1] in item.get('region_names', ())
                        and item['names'] == [region[1]]
                        and not any(e['file'] == item['file'] and link[1] in e['names'] for e in headings)):
                    issues.append(f"{item['file']}:{item['line']} uses the region name {region[1]!r} as its h1. "
                        f"The destination reference {refs[0]} shows {link[1]!r} as its main heading "
                        f"({node.id}). Check the page and retain the region name.")
    return list(dict.fromkeys(issues))


def caption_problems(tree, descriptions, evidence):
    """Review a copied accessible name only when neighboring screenshot captions identify the same group."""
    groups = {}
    for e in evidence:
        if e.get('readout') and len(e['names']) == 1:
            groups.setdefault((e['file'], e['readout']['group']), []).append(e)
    issues = []
    for group in groups.values():
        if len(group) < 3:
            continue
        names = {e['names'][0] for e in group}
        if len(names) != len(group):
            continue
        actual = [e['readout']['caption'] for e in group]
        candidates = {}
        for node in tree.nodes.values():
            if not names.issubset({m[1] for m in PAIR.finditer(node.text) if m[2].lower() == 'status'}):
                continue
            for image in node.images:
                ref = image['reference']
                for captions in vision.caption_groups(descriptions.get(ref) or {}):
                    if len(captions) == len(actual) and sum(a != b for a, b in zip(actual, captions)) <= 1:
                        candidates[tuple(captions)] = ref
        if len(candidates) == 1:
            captions, ref = next(iter(candidates.items()))
            for e, current, caption in zip(group, actual, captions):
                if current == e['names'][0] and current != caption:
                    issues.append(f"{e['file']}:{e['line']} shows {current!r} beside the status of that name. "
                        f"{ref} shows {caption!r} in this group. Check the visible caption separately "
                        "and preserve the declared accessible name and the live value.")
    return issues


def named_record_scopes(tree):
    """Only an explicit positive postcondition can require named records in this collection."""
    scopes = {}
    if not tree:
        return scopes
    postcondition = re.compile(r'(?:^|[.;]\s*)(?:The )?["“]?([^"”;\n.]+?)["”]?\s+'
        r'(?:contains|shows|lists|displays)\s+(?:(?:exactly|those|these|the|a|all)\s+)*'
        r'(?:(?:[1-9]\d*|one|two|three|four|five|six|seven|eight|nine|ten)\s+)?'
        r'named records?(?=[.;]|$)', re.I)
    for node in tree.nodes.values():
        declared = {name for name, role in PAIR.findall(node.text) if role.lower() in {'region', 'group', 'list', 'table'}}
        for scenario in node.scenarios:
            for step in scenario.get('steps') or []:
                for key, value in step_items(step):
                    if key != 'then' or not isinstance(value, str) or 'named' not in value.lower():
                        continue
                    for match in postcondition.finditer(' '.join(value.split())):
                        if match[1] in declared:
                            scopes.setdefault(match[1], scenario.get('id') or node.id)
    return scopes


_ITEM_ACTION = re.compile(
    r'(?:"([^"\n]{1,90})"|“([^”\n]{1,90})”|`([^`\n]{1,90})`)'
    r'(?:\s+(button|link)\b|\s*\(role=(button|link)\))', re.I)
_ITEM_MODIFIER = r'(?:(?:eligible|visible|selected|changed|editable|available)\s+)?'
_ITEM_BEFORE = re.compile(
    r'\b(?:each|every)\s+' + _ITEM_MODIFIER +
    r'[\w-]+\s+(?:has|contains|includes|offers|shows|displays)\s+(?:(?:a|an|the)\s+)?$', re.I)
_ITEM_AFTER = re.compile(
    r'\s+(?:on|in|for|within)\s+(?:each|every|any|an?)\s+' + _ITEM_MODIFIER +
    r'(?:item|record|card|row|entry|file|cell|line|result|message|task|field)\b', re.I)


def item_actions(tree):
    """Name and item context from requirement prose. An example's first click is not a scope."""
    pairs = {}
    for node in tree.nodes.values():
        text = ui_passage(node.text)
        for match in _ITEM_ACTION.finditer(text):
            prefix = re.split(r'[.;!?]|\bbut\b', text[max(0, match.start() - 160):match.start()], flags=re.I)[-1]
            before = _ITEM_BEFORE.search(prefix)
            after = _ITEM_AFTER.match(text, match.end())
            if not before and not after:
                continue
            end = after.end() if after else match.end()
            if (_NEGATIVE.search(prefix)
                    or re.search(r'\b(?:omit|hide|exclude|remove)s?\s+(?:(?:a|the)\s+)?$', prefix, re.I)
                    or _NEGATIVE_AFTER.match(text, end)):
                continue
            name = match[1] or match[2] or match[3]
            if name.strip() and not NAME_SLOT.search(name):
                key = ((match[4] or match[5]).lower(), name)
                clause = (before[0] if before else '') + text[match.start():end]
                pairs.setdefault(key, (node.id, ' '.join(clause.split())))
    return pairs


def _entry_field(openings, evidence):
    """Report a possible name collision, never require a particular control or page."""
    for sid, name in openings.items():
        matches = [e for e in evidence if e['names'] == [name] and not e.get('dynamic')]
        if any(e['role'] in ('link', 'button', 'tab', 'menuitem') for e in matches):
            continue
        fields = [e for e in matches if e['role'] in ('combobox', 'textbox', 'searchbox', 'spinbutton')]
        if len(fields) == 1:
            field = fields[0]
            return (f"{field['file']}:{field['line']} renders a {field['role']} named {json.dumps(name, ensure_ascii=False)}. "
                    f"{sid} opens a same-named entry. Verify the actual path as that actor before using the field. "
                    "Dynamic navigation may already provide it. Preserve the field and its scope.")


def check(output: Path, spec, tree, *, review_titles=False, review_feedback=False, review_current=False,
        record_scopes=None, row_actions=None, reentries=None, openings=None, review_empty_read=False,
        review_choice=False, item_actions=None) -> dict:
    scanner = Path(__file__).with_name("jsx_roles.cjs").resolve()
    args = ["node", str(scanner), str(output.resolve())]
    advisories = web_profile.feedback(spec)
    review_feedback = review_feedback and advisories
    current = state_values(tree).get('current', []) if review_current else []
    collections = named_record_scopes(tree) if review_titles and record_scopes is None else record_scopes or {}
    if not advisories:
        collections = {}
    guarded = advisories and not review_titles and bool(reentries)
    review_empty_read = advisories and not review_titles and review_empty_read
    review_choice = advisories and not review_titles and review_choice
    indexed = advisories and not review_titles and bool(item_actions)
    review = any((review_titles, review_feedback, current, collections, guarded, review_empty_read, review_choice, indexed))
    if review:
        args.append('--review')
    if guarded:
        args.append('--guarded-actions')
    if review_empty_read:
        args.append('--empty-read')
    if review_choice:
        args.append('--choice-reset')
    if indexed:
        args.append('--indexed-actions')
    if review_feedback and not review_titles:
        args.append('--read-links')
        if row_actions:
            args.extend(['--row-actions', json.dumps([[pair, labels] for pair, (_, _, labels) in row_actions.items()])])
    if current:
        args.append('--current')
    if collections:
        args.extend(['--record-collections', json.dumps(sorted(collections))])
    code, text = checks.run(args, output, timeout=60)
    if code:
        return {"checker_error": text[-2000:], "problems": {}, "counts": {}}
    try:
        scan = json.loads(text)
        evidence = scan['elements'] if review else scan
        result = evaluate_free(tree, evidence) if spec.get('free') else evaluate(spec, tree, evidence)
        if advisories and openings and not review_titles and (note := _entry_field(openings, evidence)):
            result['opening_review'] = [note]
        if indexed:
            for hit in scan.get('indexedActions', []):
                source = item_actions.get((hit['role'], hit['name']))
                if source:
                    rid, clause = source
                    result['item_review'] = [
                        f"{hit['file']}:{hit['line']} renders this action under a map index === 0 condition. "
                        f"{rid} says {clause}. Check the intended scope on a later eligible item, including "
                        "one beyond a short preview. Verify the saved target. Keep intentional limits."]
                    break
        if review_current:
            result['aria_current'] = lint.current_problems(evidence, current)
        if advisories and review and scan['feedback']:
            result['feedback_review'] = scan['feedback']
        if review_feedback and not review_titles and row_actions and (row := scan.get('rowAction')):
            rid, clause, _ = row_actions[tuple(row['pair'])]
            note = (f"{row['file']}:{row['plainLine']} and :{row['linkLine']} render {row['plain']} as text "
                    f"and {row['linked']} in a link. Check the row against {rid}: {json.dumps(clause, ensure_ascii=False)}. "
                    "If this is that collection, activate each field separately and verify the same destination. "
                    "A shared handler can already cover both.")
            result.setdefault('feedback_review', []).append(note)
            del result['feedback_review'][8:]
        if review_feedback and not review_titles and scan.get('navigation'):
            result['navigation_review'] = scan['navigation']
        if review_empty_read and scan.get('emptyRead'):
            result['empty_read_review'] = [scan['emptyRead']]
        if review_choice and scan.get('choiceReset'):
            result['choice_review'] = [scan['choiceReset']]
        if guarded:
            for name in dict.fromkeys(reentries.values()):
                candidates = [e for e in evidence if e.get('guarded') and e['names'] == [name]]
                if len(candidates) != 1:
                    continue
                element = candidates[0]
                matches = [sid for sid, label in reentries.items() if label == name]
                result['reentry_review'] = [
                    f"{element['file']}:{element['line']} conditionally returns a {element['role']} "
                    f"sharing a name with two actions in {', '.join(matches[:3])}. Check whether it is "
                    "involved and reachable after the earlier action. Other paths may work. Preserve access rules."]
                break
        if collections:
            findings = []
            for element in evidence:
                if bare := element.get('bare_records'):
                    name = bare['name']
                    findings.append(f"{element['file']}:{bare['line']}: {collections[name]} requires named records "
                        f"in {name!r}. This map returns plain text wrappers. Give each record its own semantic "
                        "element and accessible name using the source's naming convention.")
            if findings:
                result['record_review'] = findings
        cache = output / '.arcgen/vision.json'
        if review_titles and cache.is_file():
            try:
                descriptions = json.loads(cache.read_text())
                result['page_titles'] = title_problems(tree, descriptions, evidence)
                result['readout_captions'] = caption_problems(tree, descriptions, evidence)
            except (OSError, ValueError, TypeError, AttributeError) as error:
                result['title_checker_error'] = str(error)[:200]
        return result
    except Exception as error:  # noqa: BLE001 - a checker bug must never stop compile and build
        return {"checker_error": f"{type(error).__name__}: {error}", "problems": {}, "counts": {}}
