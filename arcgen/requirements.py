"""Load requirements.yaml into a tree and render compact requirement text for prompts."""

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import re

import yaml

from arcgen import seeds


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


def source_texts(node) -> list[str]:
    texts = [node.text]
    for scenario in node.scenarios:
        for step in scenario.get("steps") or []:
            texts.extend(str(value) for key, value in step.items() if key.lower() in {"given", "when", "then"})
    return texts


EXCERPT = re.compile(r'\b(?:excerpt|snippet)s?\b', re.I)


def excerpt_examples(tree: Tree) -> list[dict]:
    """Example fields from requirements that ask for a text excerpt without specifying its length."""
    size = re.compile(r'\b(?:character|char|word|byte|code unit|line|sentence|grapheme)s?\b'
                      r'|\b(?:first|maximum|limit(?:ed to)?)\s+\d', re.I)
    sample = re.compile(r'\b(?:example|sample) (?:[\w-]+ ){0,2}(body|text|description|content)\s*'
                        r'(?:is\s*:\s*|:\s*)([^\n]+)', re.I)
    examples = []
    for node in tree.nodes.values():
        clauses = [text.split('Seed prerequisites')[0] for text in source_texts(node)]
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


def load(directory: Path) -> Tree:
    root = yaml.safe_load((directory / "requirements.yaml").read_text(encoding="utf-8-sig"))
    if not isinstance(root, dict):
        raise ValueError("requirements.yaml must contain a requirement object")
    nodes: dict[str, Requirement] = {}

    def visit(node: dict, parent: str | None) -> str:
        rid = str(node.get("id") or f"REQ-{len(nodes) + 1}")
        description = node.get("description") or {}
        text = description.get("text", "") if isinstance(description, dict) else str(description)
        images = description.get("image") or [] if isinstance(description, dict) else []
        requirement = Requirement(rid, str(node.get("name", "")), str(text).strip(), parent,
            [image for image in images if isinstance(image, dict) and image.get("reference")],
            [scenario for scenario in node.get("scenarios") or [] if isinstance(scenario, dict)])
        nodes[rid] = requirement
        dependencies = node.get("dependencies")
        if isinstance(dependencies, list):
            requirement.dependencies = [dep for dep in dependencies if isinstance(dep, str)]
        requirement.children = [visit(child, rid) for child in node.get("children") or [] if isinstance(child, dict)]
        return rid

    return Tree(visit(root, None), nodes)


def render(tree: Tree, ids=None, scenarios: bool = True) -> str:
    """Render the selected requirements (default: all) with their ancestors for context."""
    selected = set(tree.nodes) if ids is None else {ancestor for rid in ids for ancestor in tree.lineage(rid)}
    lines = []
    for rid, node in tree.nodes.items():
        if rid not in selected:
            continue
        depth = len(tree.lineage(rid)) - 1
        lines.append(f"{'#' * min(depth + 2, 6)} {rid}: {node.name}")
        if node.dependencies:
            lines.append("Depends on: " + ", ".join(node.dependencies))
        if node.text:
            lines.append(node.text)
        for image in node.images:
            lines.append(f"Reference image {image.get('id', '')}: {image['reference']} (page: {image.get('page', '')})")
        if scenarios:
            for scenario in node.scenarios:
                lines.append(f"Scenario {scenario.get('id', '')}: {scenario.get('name', '')}")
                for step in scenario.get("steps") or []:
                    if step.get("id"):
                        lines.append(f"  Step {step['id']}")
                    for key in ("Given", "When", "Then"):
                        value = step.get(key, step.get(key.lower()))
                        if value:
                            lines.append(f"  {key}: {value}")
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


def prompt(tree: Tree, ids=None, *, seed_refs=None) -> str:
    """Self-contained model view. Extractors and validation continue to use the original tree."""
    return _share_prose(seeds.share_repeated(render(tree, ids), seed_refs))
