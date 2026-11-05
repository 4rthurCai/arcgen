"""Multi-file text blocks exchanged with the model, and guarded writes into the output tree."""

import re
from pathlib import Path, PurePosixPath

FORMAT = """Output format: one block per file, nothing outside the blocks.
=== FILE: <relative/path>
<complete file content>
=== END FILE
Always write complete files (never diffs or ellipses)."""

_BLOCK = re.compile(r"^=== FILE: *(?P<path>\S+) *\n(?P<body>.*?)^=== END FILE *$", re.S | re.M)
_FENCE = re.compile(r"^```[a-zA-Z]*\n(.*)\n```\s*$", re.S)


def parse_blocks(text: str) -> dict[str, str]:
    files = {}
    for match in _BLOCK.finditer(text):
        path = match.group("path").strip()
        if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts or "\\" in path:
            raise ValueError(f"Unsafe file path: {path}")
        body = match.group("body")
        fenced = _FENCE.match(body.strip("\n"))
        if fenced:
            body = fenced.group(1)
        files[str(PurePosixPath(path))] = body.rstrip() + "\n"
    if not files:
        raise ValueError("No '=== FILE: path' blocks were found")
    return files


def format_blocks(files: dict[str, str]) -> str:
    return "\n".join(f"=== FILE: {path}\n{content.rstrip()}\n=== END FILE" for path, content in files.items())


def checked_parse(allowed):
    """Return a parser that rejects paths outside `allowed` (a predicate on relative paths)."""
    def parse(text: str) -> dict[str, str]:
        files = parse_blocks(text)
        rejected = [path for path in files if not allowed(path)]
        if rejected:
            raise ValueError(f"These paths are not yours to write: {', '.join(rejected)}")
        return files
    return parse


def write(root: Path, files: dict[str, str]) -> None:
    base = root.resolve()
    for relative, content in files.items():
        target = (base / relative).resolve()
        if base not in target.parents:
            raise ValueError(f"Refusing to write outside the output directory: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def read(root: Path, paths) -> dict[str, str]:
    return {path: (root / path).read_text(encoding="utf-8") for path in paths if (root / path).is_file()}
