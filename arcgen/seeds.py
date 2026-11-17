"""Every scenario's seed prerequisites merged into one startup dataset, after cirno's contracts.extract_seeds.

Sources repeat a dataset ("verified account directory") in many scenarios, each with the records that scenario
needs. Merged once, the session sees the whole dataset it must seed, and values that disagree are listed.
"""

import json
from pathlib import Path
import re

HEADER = re.compile(r"Seed prerequisites[^\n]*:[ \t]*\n")
ENTRY = re.compile(r"^\s*-\s+([^:\n]+?):\s*([\[{].*[\]}])\s*$")
# Keys that identify a record, in order of preference; their values are what tests type or look for.
IDENTITY = ("id", "email", "username", "slug", "code", "name", "title")
SHOWN = ("email", "username", "slug", "code", "name", "title", "number")
PROMPT_CHARS = 24000


def in_given(text: str) -> dict:
    """The JSON datasets a Given clause lists under its seed prerequisites."""
    found = {}
    for header in HEADER.finditer(text):
        for line in text[header.end():].splitlines():
            match = ENTRY.match(line)
            if not match:
                if line.strip():
                    break
                continue
            try:
                found[match.group(1).strip()] = json.loads(match.group(2))
            except ValueError:
                continue
    return found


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


def extract(tree) -> tuple[dict, list[dict]]:
    merged, conflicts = {}, []
    for node in tree.nodes.values():
        for scenario in node.scenarios:
            for step in scenario.get("steps") or []:
                given = str(step.get("Given", step.get("given")) or "")
                for key, value in in_given(given).items():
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


def render(tree) -> str:
    merged, conflicts = extract(tree)
    if not merged:
        return ""
    text = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
    if len(text) > PROMPT_CHARS:
        text = text[:PROMPT_CHARS] + " ... (truncated; the scenarios hold the rest)"
    lines = ["Seed data the scenarios assume, merged from every scenario's seed prerequisites (dataset: records). "
        "Insert all of it at startup through seed.json (or the routes' own startup code), idempotently: the tests never "
        "create these records.", text]
    if conflicts:
        lines.append("Values that differ between scenarios (read those scenarios and make each one possible):")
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
