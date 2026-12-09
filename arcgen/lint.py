"""Deterministic accessibility lints for patterns the role contract cannot see (unannotated prose names)."""

import json
import re
from pathlib import Path

LABEL = re.compile(r"<label\b[^>]*>(?P<inner>.*?)</label>", re.S)
DECORATION = re.compile(r"""^[\s*:：]*$""")
STRING_EXPR = re.compile(r"""\{\s*["'`]([^"'`]*)["'`]\s*\}""")
ARIA_LABEL = re.compile(r"""aria-label=\{?["'`](?P<name>[^"'`]*?[:：*]\s*|\s*\*[^"'`]*)["'`]""")
IGNORED_JS = re.compile(r'''//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' ''', re.S | re.X)
INTEROP = re.compile(r'\bnew\s+(?:window\.)?CustomEvent\s*\(|\bdispatchEvent\s*\(|'
    r'\bMutationObserver\b|\bdocument\s*\.\s*querySelector(?:All)?\s*\(')
INTEROP_SUFFIXES = {'.ts', '.tsx', '.js', '.jsx', '.mts', '.cts', '.mjs', '.cjs'}


def interop_problems(source: str, relative: str, output: Path | None = None) -> list[str]:
    """Model-owned code cannot invent a cross-module event or manipulate someone else's DOM."""
    if (Path(relative).suffix not in INTEROP_SUFFIXES
            or not any(name in source for name in ('CustomEvent', 'dispatchEvent', 'MutationObserver', 'querySelector'))):
        return []
    code = None
    if output is not None and (output / 'node_modules/typescript').is_dir():
        from arcgen import checks
        status, result = checks.run(['node', str(Path(__file__).with_name('interop_source.cjs').resolve())],
            output, timeout=15, input_text=json.dumps({'code': source, 'file': relative}))
        if not status:
            try:
                masked = json.loads(result)
                if isinstance(masked, str):
                    code = masked
            except ValueError:
                pass
    if code is None:
        code = IGNORED_JS.sub(lambda m: ''.join('\n' if c == '\n' else ' ' for c in m[0]), source)
    return [f'{relative}:{code.count(chr(10), 0, match.start()) + 1}: forbidden cross-module primitive '
        f'{match[0]}. Implement shared actions in their bound owner. For Layout-to-page state use declared '
        'url_state with navigate/useSearchParams; use React props/state/refs inside one module.'
        for match in INTEROP.finditer(code)]


def current_problems(elements, required: list[str]) -> dict[str, list[str]]:
    """Compare possible rendered current-state values with the source's declared choices."""
    problems = {}
    if not required:
        return problems
    allowed = set(required) | {'false', ''}
    for element in elements:
        wrong = sorted(set(element.get('aria_current', ())) - allowed)
        if wrong:
            path = element['file']
            values = ', '.join(json.dumps(v) for v in wrong)
            problems.setdefault(path, []).append(
                f"{path}:{element['line']}: aria-current can render {values}. "
                f"The source requires current={'/'.join(required)} on the selected item.")
    return problems


def interop_files(output: Path) -> dict[str, list[str]]:
    result = {}
    for root in ['frontend/src/pages', 'frontend/src/components']:
        for path in sorted((output / root).rglob('*')):
            if path.suffix not in INTEROP_SUFFIXES or not path.is_file():
                continue
            relative = str(path.relative_to(output))
            messages = interop_problems(path.read_text(encoding='utf-8', errors='replace'), relative, output)
            if messages:
                result[relative] = messages
    return result


def _decorated(inner: str) -> bool:
    """True when a label holds decoration (asterisks, colons, aria-hidden parts) beside its name."""
    if "aria-hidden" in inner:
        return True
    literals = [match.group(1) for match in STRING_EXPR.finditer(inner)]
    text_parts = [part for part in re.split(r"<[^>]*>|\{[^}]*\}", inner) if part.strip()]
    parts = [part.strip() for part in literals + text_parts if part.strip()]
    if any(DECORATION.match(part) for part in parts):
        return True
    return any(part.endswith((":", "：")) or part.startswith("*") for part in parts)


# Attributes may hold `{() => go(`/x/${id}`)}`, so braces (two levels) are skipped when finding the tag end.
ATTRS = r"(?P<attrs>(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*)"
CONTROL = re.compile(r"<(?P<tag>button|Link|a)\b" + ATTRS + r">(?P<inner>.*?)</(?P=tag)>", re.S)
EXPRESSION = re.compile(r"\{(?!\s*/\*)([^{}]|\{[^{}]*\})*\}")


def _text_parts(inner: str) -> list[str]:
    """Text-bearing children of a control: JSX expressions and literal text, tags stripped."""
    expressions = [match.group(0) for match in EXPRESSION.finditer(inner)
        if not re.fullmatch(r"\{\s*(['\"`]\s*['\"`])?\s*\}", match.group(0))]
    literal = EXPRESSION.sub(" ", inner)
    literal = re.sub(r"<[^>]*>", " ", literal)
    return expressions + [word for word in literal.split() if word.strip()]


def list_entry_problems(source: str, relative: str) -> list[str]:
    """List entries opened by name (`"{item name}"(role=button)`) must not mix other text into that name."""
    problems = []
    for match in CONTROL.finditer(source):
        if "aria-label" in match.group("attrs"):
            continue
        window = source[max(0, match.start() - 400):match.start()]
        if ".map(" not in window:
            continue
        parts = _text_parts(match.group("inner"))
        dynamic = [part for part in parts if part.startswith("{")]
        if dynamic and len(parts) >= 2:
            line = source.count("\n", 0, match.start()) + 1
            problems.append(f"{relative}:{line}: list entry <{match.group('tag')}> renders extra text besides the item "
                "name, so its accessible name is not the item's exact name (tests select entries by exact name). "
                "Keep only the name inside the control, or set aria-label to the name, and move descriptions, "
                "dates and badges outside the control.")
    return problems


LINK_TAG = re.compile(r"<(?:Link|a)\b[^>]*>")
BUTTON_TAG = re.compile(r"<button\b" + ATTRS + r">", re.S)
# Skip quoted values and JSX expressions of other attributes when looking for a literal role.
BUTTON_ATTR = re.compile(r'''(?<![\w:-])(?P<link>role\s*=\s*(?:"link"|'link'|\{\s*(?:"link"|'link'|`link`)\s*\}))'''
    r'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\{(?:[^{}]|\{[^{}]*\})*\}''', re.S)
LINK_ROLE = re.compile(r"\brole=\{?[\"']([a-z]+)[\"']")
HASH_HREF = re.compile(r"""\bhref=\{?[`"']#""")
PICKER_LINK = re.compile(r"<a\s+" + ATTRS + r">", re.S)
JSX_ATTRIBUTE = re.compile(r'''\s*(?:\{(?P<spread>\.\.\.[^{}]+)\}|(?P<name>[\w$:-]+)(?:\s*=\s*
    (?P<value>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\{(?:[^{}]|\{[^{}]*\})*\}))?)''', re.X)


def picker_link_note(source: str, relative: str) -> str:
    """A placeholder anchor with a dismissed navigation is still a link to the browser."""
    if 'preventDefault' not in source or '#' not in source:
        return ''
    for tag in PICKER_LINK.finditer(source):
        # Check whole attributes, so a conditional URL, a different failure-state
        # field or a quote in a callback cannot stand in for a literal hash.
        attrs = {}
        rest = tag['attrs'].rstrip()
        while rest and (item := JSX_ATTRIBUTE.match(rest)):
            if item['spread']:
                attrs.clear()  # a later spread may replace either attribute
            else:
                attrs[item['name']] = item['value'] or ''
            rest = rest[item.end():]
        if rest or any(name in attrs for name in ('role', 'download', 'target')):
            continue
        href = attrs.get('href', '').removeprefix('{').removesuffix('}').strip()
        click = attrs.get('onClick', '')
        if href not in ('"#"', "'#'", '`#`') or not click.startswith('{') or not re.search(
                r'\b\w+\.preventDefault\s*\(', IGNORED_JS.sub('', click)):
            continue
        line = source.count('\n', 0, tag.start()) + 1
        return (f'{relative}:{line}: this link has href="#" and cancels navigation. '
            'For a field selection or other in-place action, use a button. For a navigation target, '
            'keep the link and give it the actual destination.')
    return ''


def button_link_problems(source: str, relative: str) -> list[str]:
    problems = []
    for match in BUTTON_TAG.finditer(source):
        if any(attr['link'] for attr in BUTTON_ATTR.finditer(match['attrs'])):
            line = source.count("\n", 0, match.start()) + 1
            problems.append(f'{relative}:{line}: <button role="link"> hides the button role. For an in-place '
                'choice, keep the native button. For a source-defined link, render its real destination with href or Link.')
    return problems


def link_problems(source: str, relative: str) -> list[str]:
    """Overridden native roles and placeholder links used for actions."""
    problems = button_link_problems(source, relative)
    for match in LINK_TAG.finditer(source):
        tag, line = match.group(0), source.count("\n", 0, match.start()) + 1
        role = LINK_ROLE.search(tag)
        if role and role.group(1) != "link":
            problems.append(f"{relative}:{line}: a link with role=\"{role.group(1)}\" is no longer a link to tests; drop "
                "the role (menu entries that open a page stay links), or make an in-place action a <button>.")
        if HASH_HREF.search(tag):
            problems.append(f"{relative}:{line}: an <a href=\"#...\"> used as a control; options and actions that do "
                "not open a page are <button>s named by the option.")
    return problems


def label_problems(output: Path) -> dict[str, list[str]]:
    """Map frontend files to label problems; getByLabel matches the label's full text, hidden parts included."""
    problems: dict[str, list[str]] = {}
    for path in sorted((output / "frontend" / "src").rglob("*.tsx")):
        relative = str(path.relative_to(output))
        if "/lib/" in relative:
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        for message in list_entry_problems(source, relative) + link_problems(source, relative):
            problems.setdefault(relative, []).append(message)
        for match in ARIA_LABEL.finditer(source):
            line = source.count("\n", 0, match.start()) + 1
            problems.setdefault(relative, []).append(
                f"{relative}:{line}: aria-label {match.group('name')!r} carries a colon or asterisk; use exactly the "
                "name from the requirement (accessible names are matched exactly).")
        for match in LABEL.finditer(source):
            if _decorated(match.group("inner")):
                line = source.count("\n", 0, match.start()) + 1
                problems.setdefault(relative, []).append(
                    f"{relative}:{line}: <label> contains decoration (asterisk, colon or an aria-hidden part). "
                    "Playwright getByLabel matches the label's full text, so the <label> must contain exactly the "
                    "field name. Move required markers and colons into a sibling element outside the <label>.")
    return problems
