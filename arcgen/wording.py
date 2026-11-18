"""Names the source uses that appear nowhere in the app's code, without a model (after cirno's vocabulary.py).

Models quietly "correct" odd wording, and tests written by the same model share the mistake; a text comparison has
neither problem. It cannot tell intent (a value may only exist at runtime), so findings are prompts to verify.
Declared "Name"(role=x) pairs are checked with their roles by contract.evaluate_free.
"""

from pathlib import Path
import re

from arcgen import contract, source_copy

NAME = r"[A-Z][\w'’-]*(?: [A-Z][\w'’-]*)*"
# A capitalised name right after a verb of navigating or activating is a name in the interface, not test data.
ACTION = re.compile(r"(?:\b(?:[Cc]licks?|[Ss]elects?|[Cc]hooses?|[Aa]ctivates?|[Oo]pens?|[Hh]overs?|[Rr]eturns? to|"
    rf"[Nn]avigates? to|[Rr]eaches)(?: the| on)? )({NAME})\b")
PLACEHOLDER = re.compile(r"\b[Pp]laceholder (?:text )?([^,;:\n\"(]{3,80}?\.?)(?=,| and |;|\n|\s*$)")
QUOTED = source_copy.QUOTED
SOURCE_SUFFIXES = {".ts", ".tsx", ".css", ".html", ".json", ".sql"}
MIN_LENGTH = 3
SHOWN = 40


def names(tree) -> dict[str, set[str]]:
    """Each quoted, action-named or placeholder name with how the source uses it, seed JSON left out."""
    found: dict[str, set[str]] = {}
    for node in tree.nodes.values():
        for text in contract._texts(node):
            rest = contract.PAIR.sub(" ", text.split("Seed prerequisites")[0])
            for name in QUOTED.findall(rest):
                # Text between a closing and the next opening quote starts or ends with a space; a name does not.
                if name == name.strip() and not re.search(r"[{<]", name):
                    found.setdefault(name, set()).add("quoted")
            for name in ACTION.findall(rest):
                if len(name) >= MIN_LENGTH:
                    found.setdefault(name, set()).add("action")
            for name in PLACEHOLDER.findall(rest):
                found.setdefault(name.strip(), set()).add("placeholder")
    return found


def app_text(output: Path) -> str:
    """Everything the app could display, seeded data included."""
    parts = []
    for root in ("frontend/src", "backend/src", "frontend/index.html"):
        path = Path(output) / root
        items = [path] if path.is_file() else sorted(path.rglob("*")) if path.is_dir() else []
        parts += [item.read_text(encoding="utf-8", errors="replace") for item in items
            if item.is_file() and item.suffix in SOURCE_SUFFIXES and item != Path(output) / source_copy.APP_PATH]
    return "\n".join(parts)


def missing(output: Path, tree) -> list[str]:
    """Absent names, action names first (they are controls and pages), then quoted text and placeholders."""
    text = app_text(output)
    # Count an ID used by the app, never the compiler's dictionary of every possible spelling.
    used = set(re.findall(r'''\buiText\s*\[\s*['"]([^'"]+)['"]\s*\]''', text))
    mapped = {p['name'] for cid, p in source_copy.catalog(tree).items() if cid in used} if used else set()
    absent = [(0 if "action" in kinds else 1, name, kinds) for name, kinds in names(tree).items() if name not in text and name not in mapped]
    return [f'"{name}" ({", ".join(sorted(kinds))})' for _, name, kinds in sorted(absent)][:SHOWN]
