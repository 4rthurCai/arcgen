"""Load requirements.yaml into a tree and render compact requirement text for prompts."""

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from string import punctuation
import json
import re
from urllib.parse import unquote, urlsplit

import yaml

from arcgen import requirement_ids, requirement_yaml, seeds


@dataclass
class Requirement:
    id: str
    name: str
    text: str
    parent: str | None
    images: list[dict] = field(default_factory=list)
    scenarios: list[dict] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    description_extra: dict = field(default_factory=dict)


@dataclass
class Tree:
    root: str
    nodes: dict[str, Requirement]

    @property
    def leaves(self) -> list[str]:
        return [rid for rid, node in self.nodes.items() if not node.children]

    def image_references(self) -> list[str]:
        seen = {}
        for node in self.nodes.values():
            for image in node.images:
                seen.setdefault(image["reference"], None)
        return list(seen)

    def lineage(self, rid: str) -> list[str]:
        chain = []
        while rid is not None:
            chain.append(rid)
            rid = self.nodes[rid].parent
        return chain[::-1]


def step_items(step):
    """Case-insensitive string keys, retaining opaque keys, values and source order."""
    for key, value in step.items():
        yield key.lower() if isinstance(key, str) else key, value


def unambiguous_step(step):
    """For inferences requiring a single value per field, abstain on collisions."""
    fields = dict(step_items(step))
    return fields if len(fields) == len(step) else {}


def source_texts(node) -> list[str]:
    texts = [node.text]
    for scenario in node.scenarios:
        for step in scenario.get("steps") or []:
            texts.extend(str(value) for key, value in step_items(step) if key in {"given", "when", "then"})
    return texts


def prose_texts(node, *, preserve_offsets=False) -> list[str]:
    """Auxiliary observations omit Given dataset contents, not surrounding source prose."""
    texts = [node.text]
    for scenario in node.scenarios:
        for step in scenario.get('steps') or []:
            for key, value in step_items(step):
                if key in {'given', 'when', 'then'}:
                    text = str(value)
                    texts.append(seeds.prose_view(text, preserve_offsets=preserve_offsets)[0]
                                 if key == 'given' else text)
    return texts


_EXISTING = re.compile(r'\b(?:pre[- ]?provision(?:s|ed)?|seeded|existing|already (?:has|contains))\b', re.I)
_RECORD_VALUE = re.compile(
    r'\b(?:titled|named|title|subject|description|filename|file(?: path)?)\s+(?:is\s+)?'
    r'(?:`([^`\n]{1,160})`|"([^"\n]{1,160})"|“([^”\n]{1,160})”)',
    re.I)


def existing_record_values(tree: Tree) -> dict[str, str]:
    """Explicit example data for existing records, retaining its source scenario."""
    values = {}
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            origin = scenario.get('id') or node.id
            for given in (text for step in scenario.get('steps') or [] for text in seeds.givens(step)):
                for _, records in seeds.given_entries(given):
                    for value in seeds.identities(records):
                        values.setdefault(value, origin)
                for clause in re.split(r'(?<=[.!?])\s+|;\s*', seeds.prose_view(given)[0]):
                    if not _EXISTING.search(clause) or re.search(r'\b(?:no|not|without|never|template|default)\b', clause, re.I):
                        continue
                    for match in _RECORD_VALUE.finditer(clause):
                        value = next(v for v in match.groups() if v is not None)
                        values.setdefault(value, origin)
    return values


_FILE_CONTENT = re.compile(r'\b(?:(?:input |uploaded? )?file(?:\x27s)? (?:exact )?contents?|'
                           r'its (?:exact )?contents?) in JSON string notation (?:is|are)\s+(?=")', re.I)


def file_literals(text):
    """Explicit input file contents. Decode exactly one JSON string, including its escape sequences."""
    for marker in _FILE_CONTENT.finditer(text):
        if marker[0].lower().startswith('its ') and not re.search(r'\bfile\b', text[:marker.start()].split('\n')[-1], re.I):
            continue
        try:
            value, end = json.JSONDecoder().raw_decode(text, marker.end())
        except ValueError:
            continue
        yield marker.end(), end, value


def ui_passage(text):
    for start, end, _ in reversed(list(file_literals(text))):
        text = text[:start] + ' ' + text[end:]
    return text


def scenario_file_inputs(scenarios):
    """One explicitly encoded text file in the scenario's Given clauses."""
    result = {}
    for scenario in scenarios:
        values = [value for step in scenario.get('steps') or [] for key, clause in step_items(step)
                  if key == 'given' for _, _, value in file_literals(str(clause))]
        if len(values) == 1:
            result[scenario['id']] = values[0]
    return result


EXCERPT = re.compile(r'\b(?:excerpt|snippet)s?\b', re.I)


def excerpt_examples(tree: Tree) -> list[dict]:
    """Example fields from requirements that ask for a text excerpt without specifying its length."""
    size = re.compile(r'\b(?:character|char|word|byte|code unit|line|sentence|grapheme)s?\b'
                      r'|\b(?:first|maximum|limit(?:ed to)?)\s+\d', re.I)
    sample = re.compile(r'\b(?:example|sample) (?:[\w-]+ ){0,2}(body|text|description|content)\s*'
                        r'(?:is\s*:\s*|:\s*)([^\n]+)', re.I)
    examples = []
    for node in tree.nodes.values():
        clauses = prose_texts(node)
        relevant = [clause for clause in clauses if EXCERPT.search(clause)]
        if not relevant:
            continue
        if any(size.search(clause) for clause in relevant):
            return []  # A different section can impose a shared length rule.
        for clause in clauses:
            for match in sample.finditer(clause):
                literal = match[2].strip()
                if literal.startswith(('"', '“')):
                    quoted = re.match(r'^["“]([^"”\n]+)["”]', literal)
                    value = quoted[1] if quoted else ''
                else:
                    value = re.split(r'(?<=[.!?])\s+', literal, maxsplit=1)[0]
                if value and not value.startswith(('{', '[', '<')):
                    examples.append({'requirement': node.id, 'field': match[1].lower(), 'value': value})
    return examples


def _keyword_steps(scenario):
    """Group successive keyword/content clauses in source order for the existing step readers."""
    steps = scenario.get('steps') or []
    if not any('keyword' in step and 'content' in step for step in steps):
        return steps
    groups = []
    current = {}
    scoped = False
    roles = ('Given', 'When', 'Then')
    previous = ''
    for step in steps:
        keyword = str(step.get('keyword', '')).strip().title()
        role = previous if keyword in ('And', 'But') else keyword
        if role not in roles or 'content' not in step:
            current = {}
            scoped = False
            previous = ''
            groups.append(step)
            continue
        # Metadata belongs to its original clause, not adjacent clauses. Keep
        # boundaries on both sides; ordinary clauses may still form one group.
        metadata = {k: v for k, v in step.items() if k not in ('keyword', 'content')}
        if not current or scoped or metadata or roles.index(role) <= roles.index(previous):
            current = {**metadata}
            scoped = bool(metadata)
            groups.append(current)
        current[role] = step['content']
        previous = role
    reserved = {s['id'] for s in groups if s.get('id')}
    for index, group in enumerate(groups, 1):
        if group.get('id') or not any(k in group for k in roles):
            continue
        group['id'] = _unused_id(f"{scenario['id']}-step-{index}", reserved)
    return groups


def _unused_id(base, reserved):
    sid = base
    suffix = 1
    while sid in reserved:
        suffix += 1
        sid = f'{base}-{suffix}'
    reserved.add(sid)
    return sid


_IMAGE_START = re.compile(r'!\[[^\]\n]*\]\(\s*')
_IMAGE_END = re.compile(r'''(?:\s+(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|\((?:\\.|[^()\\\r\n])*\)))?\s*\)''')
_IMAGE_NESTING = 32


def _image_destination(text, start):
    """Read one inline destination, balancing only its unescaped parentheses.

    This completes the existing inline-image collector, not a Markdown document
    parser. Backslash escapes are resolved before the ordinary local-path checks.
    """
    angle = text[start:start + 1] == '<'
    position = start + int(angle)
    depth = 0
    target = []
    while position < len(text):
        char = text[position]
        if char == '\\' and position + 1 < len(text) and text[position + 1] in punctuation:
            target.append(text[position + 1])
            position += 2
            continue
        if angle:
            if char == '>':
                position += 1
                break
            if char in '<\r\n':
                return None
        else:
            if ord(char) <= 32 or char == '\x7f':
                break
            if char == '(':
                depth += 1
                if depth > _IMAGE_NESTING:
                    return None  # Bound rescanning of repeated unclosed image starts.
            elif char == ')':
                if not depth:
                    break
                depth -= 1
        target.append(char)
        position += 1
    else:
        return None
    end = _IMAGE_END.match(text, position)
    if depth or not target or not end:
        return None
    return ''.join(target), end.end()


def _markdown_images(directory, text, declared):
    """Add local screenshot files named in the prose, once per owner."""
    seen = {image['reference'] for image in declared}
    root = directory.resolve()
    cursor = 0
    while match := _IMAGE_START.search(text, cursor):
        cursor = match.end()
        destination = _image_destination(text, match.end())
        if destination is None:
            continue
        target, cursor = destination
        if not target or target.startswith(('/', '#')) or re.match(r'^[\w+.-]+:', target):
            continue
        path = Path(unquote(urlsplit(target).path))
        if path.is_absolute() or path.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.webp', '.gif'}:
            continue
        try:
            path = (root / path).resolve()
            ref = path.relative_to(root).as_posix()
        except (OSError, RuntimeError, ValueError):
            continue
        if ref not in seen and path.is_file():
            declared.append({'reference': ref})
            seen.add(ref)
    return declared


def load(directory: Path) -> Tree:
    root = requirement_yaml.load(directory / 'requirements.yaml')
    if not isinstance(root, dict):
        raise ValueError("requirements.yaml must contain a requirement object")
    reserved, used = requirement_ids.source_ids(root)
    nodes: dict[str, Requirement] = {}

    def visit(node: dict, parent: str | None) -> str:
        explicit = node.get('id')
        rid = str(explicit) if explicit is not None and explicit != '' else _unused_id(f'REQ-{len(nodes) + 1}', reserved)
        description = node.get("description") or {}
        text = description.get("text", "") if isinstance(description, dict) else str(description)
        images = description.get("image") or [] if isinstance(description, dict) else []
        declared = [image for image in images if isinstance(image, dict) and image.get("reference")]
        requirement = Requirement(rid, str(node.get("name", "")), str(text).strip(), parent,
            _markdown_images(directory, str(text), declared),
            [dict(scenario) for scenario in node.get("scenarios") or []])
        requirement.extra = {key: value for key, value in node.items()
            if key not in {'id', 'name', 'description', 'scenarios', 'children', 'dependencies'}}
        if isinstance(description, dict):
            requirement.description_extra = {key: value for key, value in description.items()
                if key not in {'text', 'image'}}
        nodes[rid] = requirement
        # source_ids validated the list; references use the same string identity as declarations.
        requirement.dependencies = [str(dep) for dep in node.get("dependencies") or []]
        requirement.children = [visit(child, rid) for child in node.get("children") or [] if isinstance(child, dict)]
        return rid

    tree = Tree(visit(root, None), nodes)
    # The suite uses the first word of each test title as its scenario identity.
    # Reserve explicit IDs across the whole tree before naming anonymous scenarios.
    for node in nodes.values():
        for position, scenario in enumerate(node.scenarios, 1):
            if scenario.get('id') is None or scenario.get('id') == '':
                base = re.sub(r'[^\w.-]', '_', f'SCN-{node.id}-{position}')
                scenario['id'] = _unused_id(base, used)
            else:
                scenario['id'] = str(scenario['id'])
            if scenario.get('steps'):
                scenario['steps'] = [dict(step, id=str(step['id']))
                    if step.get('id') is not None and step['id'] != '' else dict(step)
                    for step in scenario['steps']]
                scenario['steps'] = _keyword_steps(scenario)
    return tree


def _clauses(step):
    """Retain each source key so case variants cannot erase or duplicate a clause."""
    for key, value in step.items():
        if isinstance(key, str) and key.lower() in {'given', 'when', 'then'} and value:
            yield key, key.capitalize(), value


def scenario_counts(tree):
    counts = [sum(1 for step in s.get('steps') or [] for _ in _clauses(step))
              for node in tree.nodes.values() for s in node.scenarios]
    return {'scenarios': len(counts), 'clauses': sum(counts), 'scenarios_without_clauses': counts.count(0)}


def _yaml_value(value):
    # SafeLoader also accepts typed mapping keys, sets and cyclic aliases. JSON
    # alone loses their types or fails. Quote safe YAML as one line so even a
    # multiline extension value cannot impersonate the next source owner.
    encoded = yaml.safe_dump(value, allow_unicode=True, sort_keys=False, default_flow_style=True)
    return json.dumps(encoded, ensure_ascii=False)


def _field_lines(kind, values):
    """Opaque source data stays scoped; it does not become derived business guidance."""
    return [f'Uninterpreted {kind} fields (YAML): ' + _yaml_value(values)] if values else []


def _step_value_line(label, value):
    """Keep ordinary source bytes stable; fall back when JSON loses YAML data."""
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        if json.loads(encoded) == value:
            return f'  {label}: {encoded}'
    except (TypeError, ValueError):
        pass
    return f'  {label} (YAML): ' + _yaml_value(value)


_IMAGE_FIELDS = {'id', 'reference', 'page'}


def render(tree: Tree, ids=None, scenarios: bool = True, *, compact_images=False, compact_titles=False,
           include_extensions=True) -> str:
    """Render the selected requirements (default: all) with their ancestors for context."""
    selected = set(tree.nodes) if ids is None else {ancestor for rid in ids for ancestor in tree.lineage(rid)}
    image_definitions = {}
    seen_images = set()
    unshared_images = set()
    if compact_images:
        # Some packs reuse an image ID for different pages. Only a unique
        # definition inside this particular work order can stand for the full line.
        for rid in selected:
            for image in tree.nodes[rid].images:
                key = image.get('id')
                if isinstance(key, str) and re.fullmatch(r'[\w.-]+', key):
                    image_definitions.setdefault(key, set()).add((image['reference'], str(image.get('page', ''))))
                    if include_extensions and image.keys() - _IMAGE_FIELDS:
                        unshared_images.add(key)
    lines = []
    for rid, node in tree.nodes.items():
        if rid not in selected:
            continue
        depth = len(tree.lineage(rid)) - 1
        lines.append(f"{'#' * min(depth + 2, 6)} {rid}: {node.name}")
        if depth >= 5:
            # Markdown has no deeper headings; retain source scope explicitly.
            lines.append('  Source parent requirement: ' + json.dumps(node.parent, ensure_ascii=False))
        if node.dependencies:
            lines.append("Depends on: " + ", ".join(node.dependencies))
        if include_extensions:
            lines.extend(_field_lines('requirement', node.extra))
        if node.text:
            lines.append(node.text)
        if include_extensions:
            lines.extend(_field_lines('description', node.description_extra))
        for image in node.images:
            key = image.get('id', '')
            if compact_images and image.keys() == {'reference'}:
                lines.append(f"Reference image: {image['reference']}")
            elif compact_images and isinstance(key, str) and key in seen_images:
                lines.append(f"Reference image {key}")
            else:
                lines.append(f"Reference image {key}: {image['reference']} (page: {image.get('page', '')})")
                if (compact_images and isinstance(key, str) and key not in unshared_images
                        and len(image_definitions.get(key, ())) == 1):
                    seen_images.add(key)
            if include_extensions:
                lines.extend(_field_lines('image', {k: v for k, v in image.items() if k not in _IMAGE_FIELDS}))
        if scenarios:
            for position, scenario in enumerate(node.scenarios, 1):
                title = scenario.get('name', '')
                ordinal = f'Scenario {position}'
                if compact_titles and title in (f'{rid}: {node.name} - {ordinal}', f'{rid} - {node.name} - {ordinal}'):
                    title = ordinal
                lines.append(f"Scenario {scenario.get('id', '')}: {title}")
                if include_extensions:
                    lines.extend(_field_lines('scenario', {k: v for k, v in scenario.items()
                        if k not in {'id', 'name', 'steps'}}))
                for step in scenario.get("steps") or []:
                    if step.get("id"):
                        lines.append(f"  Step {step['id']}")
                    clauses = list(_clauses(step))
                    for _, role, value in clauses:
                        lines.append(f"  {role}: {value}")
                    handled = {key for key, _, _ in clauses}
                    extra = {key: value for key, value in step.items() if key not in handled | {'id', 'references'}}
                    if extra and include_extensions:
                        lines.append(_step_value_line('Uninterpreted fields', extra))
                    if 'references' in step:
                        lines.append(_step_value_line('References', step['references']))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


_PROSE = re.compile(r'^(?P<clause>  (?:Given|When|Then): |)(?P<words>[^\W\d_][^\r\n]{95,})(?=\r?$)', re.M)
_REFERENCE_GUIDE = ('[[line:N]] marks an exact source line at its first occurrence. At every later '
    'reference use those words verbatim. Only the words belong in UI text and tests.\n\n')


def _share_prose(source: str) -> str:
    if '[[line:' in source:
        return source
    counts = Counter(m['words'] for m in _PROSE.finditer(source)
        if not m['words'].startswith(('Scenario ', 'Reference image ', 'Depends on: ')) and 'Seed prerequisites' not in m['words'])
    repeated = {words for words, count in counts.items() if count > 1}
    if not repeated:
        return source
    refs = {}

    def replace(match):
        words = match['words']
        if words not in repeated:
            return match[0]
        if words in refs:
            return match['clause'] + refs[words]
        refs[words] = f'[[line:{len(refs) + 1}]]'
        return match[0] + ' ' + refs[words]

    compact = _REFERENCE_GUIDE + _PROSE.sub(replace, source)
    return compact if len(compact) < len(source) else source


def prompt(tree: Tree, ids=None, *, seed_refs=None, include_extensions=True) -> str:
    """Self-contained model view. Extractors and validation continue to use the original tree."""
    source = render(tree, ids, compact_images=True, compact_titles=True, include_extensions=include_extensions)
    return _share_prose(seeds.share_repeated(source, seed_refs))
