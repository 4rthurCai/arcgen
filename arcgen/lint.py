"""Deterministic accessibility lints for patterns the role contract cannot see (unannotated prose names)."""

import re
from pathlib import Path

LABEL = re.compile(r"<label\b[^>]*>(?P<inner>.*?)</label>", re.S)
DECORATION = re.compile(r"""^[\s*:：]*$""")
STRING_EXPR = re.compile(r"""\{\s*["'`]([^"'`]*)["'`]\s*\}""")
ARIA_LABEL = re.compile(r"""aria-label=\{?["'`](?P<name>[^"'`]*?[:：*]\s*|\s*\*[^"'`]*)["'`]""")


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


def label_problems(output: Path) -> dict[str, list[str]]:
    """Map frontend files to label problems; getByLabel matches the label's full text, hidden parts included."""
    problems: dict[str, list[str]] = {}
    for path in sorted((output / "frontend" / "src").rglob("*.tsx")):
        relative = str(path.relative_to(output))
        if "/lib/" in relative:
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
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
