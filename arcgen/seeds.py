"""Every scenario's seed prerequisites merged into one startup dataset, after cirno's contracts.extract_seeds.

Sources repeat a dataset ("verified account directory") in many scenarios, each with the records that scenario
needs. Merged once, the session sees the whole dataset it must seed, and values that disagree are listed.
"""

import json
from collections import Counter
from pathlib import Path
import re

HEADER = re.compile(r"Seed prerequisites[^\n]*:[ \t]*\r?\n")
ENTRY = re.compile(r"^\s*-\s+([^:\n]+?):\s*([\[{].*[\]}])\s*$")
# Keys that identify a record, in order of preference; their values are what tests type or look for.
IDENTITY = ("id", "email", "username", "slug", "code", "name", "title")
SHOWN = ("email", "username", "slug", "code", "name", "title", "number")
PROMPT_CHARS = 24000

# These views consume a Given, not rendered prompt lines or arbitrary UI prose.
_VIEW_HEADER = re.compile(r'^[ \t]*Seed prerequisites(?:[ \t]+\(([^()\r\n]*)\))?:[ \t]*\r?\n?$')
_VIEW_ROW = re.compile(r'^[ \t]*-[ \t]+[^:\r\n]+:[ \t]*(?P<data>[\[{])')


def _data_end(text, start):
    """Bound malformed JSON-shaped data for UI indexing; this does not validate it."""
    stack, quoted, escaped = [], False, False
    for position in range(start, len(text)):
        char = text[position]
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            stack.append(']' if char == '[' else '}')
        elif stack and char == stack[-1]:
            stack.pop()
            if not stack:
                return position + 1
    # No trustworthy end: the remaining Given cannot supply positive UI evidence.
    return len(text)


def _invalid_constant(value):
    raise ValueError(f'Not a JSON constant: {value}')


def prose_view(text: str, *, preserve_offsets=False) -> tuple[str, bool]:
    """Given prose for auxiliary readers, and whether omitted metadata is fully known.

    Mask standalone seed headers and JSON-shaped rows, preserving line breaks.
    Only citation lookup needs original offsets; ordinary readers get short gaps.
    Ordinary text ends a block and remains visible. Invalid data or
    an unfamiliar qualifier cannot establish an unconditional entry precondition.
    Raw source, seed extraction and prompt rendering do not use this projection.
    """
    if 'Seed prerequisites' not in text:
        return text, True
    lines, offset = [], 0
    for line in text.splitlines(keepends=True):
        lines.append((offset, line))
        offset += len(line)
    spans, complete, inside, rows, index = [], True, False, 0, 0
    decoder = json.JSONDecoder(parse_constant=_invalid_constant)
    while index < len(lines):
        offset, line = lines[index]
        if header := _VIEW_HEADER.fullmatch(line):
            if inside and not rows:
                complete = False
            complete = complete and header[1] in (None, 'prepared before this scenario')
            spans.append((offset, offset + len(line)))
            inside, rows = True, 0
        elif inside and (row := _VIEW_ROW.match(line)):
            start = offset + row.start('data')
            try:
                _, end = decoder.raw_decode(text, start)
                # The startup extractor accepts only a whole single-line entry.
                # A multiline JSON value is data, but cannot certify ready seeds.
                if end > offset + len(line) or not ENTRY.fullmatch(line):
                    complete = False
            except (ValueError, RecursionError):
                complete, end = False, _data_end(text, start)
            spans.append((offset, end))
            rows += 1
            while index + 1 < len(lines) and lines[index][0] + len(lines[index][1]) < end:
                index += 1
            # Non-whitespace after the data is not another dataset or ignorable metadata.
            if text[end:lines[index][0] + len(lines[index][1])].strip():
                complete, inside = False, False
        elif line.strip():
            if inside and not rows:
                complete = False
            inside = False
        index += 1
    if inside and not rows:
        complete = False
    parts, start = [], 0
    for left, right in spans:
        pattern = r'[^\r\n]' if preserve_offsets else r'[^\r\n]+'
        parts.extend((text[start:left], re.sub(pattern, ' ', text[left:right])))
        start = right
    parts.append(text[start:])
    return ''.join(parts), complete


def _compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _entries(text, *, startup=False):
    offset, inside = 0, False
    for line in text.splitlines(keepends=True):
        if startup and (header := _VIEW_HEADER.fullmatch(line)):
            inside = header[1] in (None, 'prepared before this scenario')
        elif not startup and HEADER.search(line):
            inside = True
        elif inside and (match := ENTRY.match(line)):
            yield offset, match
        elif line.strip():
            inside = False
        offset += len(line)


def given_entries(text: str):
    """Unqualified startup declarations, in source order including repeated names.

    Inline examples and unknown header qualifiers remain source for the model;
    they cannot establish an unconditional startup obligation. Lossless prompt
    sharing separately accepts rendered clause prefixes without interpreting them.
    """
    for _, match in _entries(text, startup=True):
        try:
            value = json.loads(match[2])
        except ValueError:
            continue
        yield match[1].strip(), value


def in_given(text: str, *, conflicts=None) -> dict:
    """Merge all datasets in one Given with the same policy as cross-scenario seeds."""
    found = {}
    conflicts = [] if conflicts is None else conflicts
    for key, value in given_entries(text):
        found[key] = merge(found[key], value, key, conflicts) if key in found else value
    return found


def share_repeated(text: str, seed_refs=None) -> str:
    """Render repeated seed JSON once. Each occurrence retains its own dataset name and scenario."""
    if seed_refs is not None:
        seed_refs.clear()
    if '[[seed:' in text:
        return text  # Source literals must never be mistaken for our references.
    entries = [(offset + match.start(2), match[2]) for offset, match in _entries(text) if len(match[2]) >= 32]
    refs = {}
    for value, count in Counter(value for _, value in entries).items():
        # Keep small fixtures near their scenario unless multiple repeats pay for the definition.
        if count >= (2 if len(value) >= 100 else 3):
            try:
                json.loads(value)
            except ValueError:
                continue
            refs[value] = f'[[seed:{len(refs) + 1}]]'
    if not refs:
        return text
    blocks = ['Shared seed values. Each reference below stands for its exact JSON in that scenario.\n']
    blocks.extend(f'{ref} = {value}\n' for value, ref in refs.items())
    blocks.append('\n')
    last = 0
    for start, value in entries:
        if value in refs:
            blocks.extend((text[last:start], refs[value]))
            last = start + len(value)
    blocks.append(text[last:])
    compact = ''.join(blocks)
    if len(compact) >= len(text):
        return text
    if seed_refs is not None:
        for value, ref in refs.items():
            seed_refs.setdefault(_compact(json.loads(value)), ref)
    return compact


def _same(old, new) -> bool:
    """One record when an identity key both carry agrees and none disagrees ({"email"} and {"username", "email"})."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return old == new
    shared = [key for key in IDENTITY if isinstance(old.get(key), (str, int)) and isinstance(new.get(key), (str, int))]
    return bool(shared) and all(old[key] == new[key] for key in shared) or old == new


def merge(left, right, path: str, conflicts: list[dict]):
    """Combine two variants of one dataset; records with the same identity merge, disagreeing values are listed."""
    if isinstance(left, dict) and isinstance(right, dict):
        merged = dict(left)
        for key, value in right.items():
            merged[key] = merge(left[key], value, f"{path}.{key}", conflicts) if key in left else value
        return merged
    if isinstance(left, list) and isinstance(right, list):
        merged = list(left)
        for item in right:
            index = next((i for i, old in enumerate(merged) if _same(old, item)), None)
            if index is None:
                merged.append(item)
            else:
                merged[index] = merge(merged[index], item, f"{path}[{index}]", conflicts)
        return merged
    if left != right and {"path": path, "values": [left, right]} not in conflicts:
        conflicts.append({"path": path, "values": [left, right]})
    return left


def givens(step):
    """Keep every Given in source order, with a separate dataset boundary for each."""
    for key, value in step.items():
        if isinstance(key, str) and key.lower() == 'given' and value:
            yield str(value)


def extract(tree) -> tuple[dict, list[dict]]:
    merged, conflicts = {}, []
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            for step in scenario.get("steps") or []:
                for given in givens(step):
                    for key, value in given_entries(given):
                        merged[key] = merge(merged[key], value, key, conflicts) if key in merged else value
    return merged, conflicts


def identities(value) -> list[str]:
    """Values tests type or look up (emails, usernames, names, titles, codes), each once."""
    found: dict[str, None] = {}

    def walk(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if key in SHOWN and isinstance(child, str) and 2 < len(child) <= 80:
                    found[child] = None
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
    walk(value)
    return list(found)


def _startup_refs(tree, merged, seed_refs):
    """Only reference complete datasets, preserving record order, field types and scenario variants."""
    values = {name: _compact(value) for name, value in merged.items()}
    refs = {name: seed_refs[value] for name, value in values.items() if len(value) >= 256 and value in seed_refs}
    pending = {name for name, value in values.items() if len(value) >= 512 and name not in refs}
    if not pending:
        return refs
    steps = [step for node in tree.nodes.values() for scenario in node.scenarios for step in scenario.get('steps') or []]
    ids = Counter(str(step['id']) for step in steps if step.get('id'))
    for step in steps:
        sid = step.get('id')
        if not isinstance(sid, str) or ids[sid] != 1 or not re.fullmatch(r'[\w.-]{1,120}', sid):
            continue
        clauses = list(givens(step))
        # A step pointer also has to distinguish conditional/example data in
        # sibling Given clauses. Content-bound shared refs above already do.
        names = Counter(m[1].strip() for given in clauses for _, m in _entries(given))
        for given in clauses:
            for name, value in given_entries(given):
                if name in pending and names[name] == 1 and _compact(value) == values[name]:
                    refs[name] = f'Given in {sid}'
                    pending.remove(name)
        if not pending:
            break
    return refs


def render(tree, *, seed_refs=None) -> str:
    merged, conflicts = extract(tree)
    if not merged:
        return ""
    refs = _startup_refs(tree, merged, seed_refs) if seed_refs is not None else {}
    pointers = []
    if refs:
        pointers.append('Complete startup datasets already given above:')
        pointers.extend(f'- {json.dumps(name, ensure_ascii=False)}: {refs[name]}' for name in merged if name in refs)
    inline = {name: value for name, value in merged.items() if name not in refs}
    text = _compact(inline) if inline else ''
    # On oversized inputs the existing cap may already cost less than a long directory of pointers.
    if pointers and len('\n'.join(pointers)) + len(text) >= min(len(_compact(merged)), PROMPT_CHARS):
        pointers, text = [], _compact(merged)
    if len(text) > PROMPT_CHARS:
        text = text[:PROMPT_CHARS] + " ... (truncated; the scenarios hold the rest)"
    lines = ["Seed data the scenarios assume, merged from every scenario's seed prerequisites (dataset: records). "
        "Insert all of it at startup through seed.json (or the routes' own startup code), idempotently: the tests never "
        "create these records."]
    lines.extend(pointers)
    if text:
        lines.append(text)
    if conflicts:
        lines.append("Values that differ across seed declarations (read their source clauses and make each one possible):")
        lines += [f"- {item['path']}: {json.dumps(item['values'], ensure_ascii=False)[:300]}" for item in conflicts[:30]]
    return "\n".join(lines)


def missing(output: Path, tree) -> list[str]:
    """Seed identities that appear neither in seed.json nor in any backend source, so the app cannot show them."""
    merged, _ = extract(tree)
    if not merged:
        return []
    root = Path(output) / "backend/src"
    text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix in {".ts", ".json", ".sql"}) if root.is_dir() else ""
    return [value for value in identities(merged) if value not in text]
