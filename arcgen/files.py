"""Multi-file text blocks exchanged with the model, and guarded writes into the output tree."""

import re
from pathlib import Path, PurePosixPath

FORMAT = """Output format: one block per file, nothing outside the blocks.
=== FILE: <relative/path>
<complete file content>
=== END FILE
Always write complete files (never diffs or ellipses)."""

_FENCE = re.compile(r"^```[a-zA-Z]*\n(.*)\n```\s*$", re.S)
_START = re.compile(r"^=== FILE: *(?P<path>\S+) *\n", re.M)
_END = re.compile(r"^=== END FILE *$", re.M)


def parse_blocks(text: str) -> dict[str, str]:
    files, problems = collect_blocks(text, lambda path: True)
    if problems:
        raise ValueError("; ".join(problems))
    return files


def collect_blocks(text: str, allowed) -> tuple[dict[str, str], list[str]]:
    """Keep complete safe blocks even when another block is truncated, unsafe or unowned."""
    files, problems = {}, []
    starts = list(_START.finditer(text))
    for index, match in enumerate(starts):
        path = match.group("path").strip()
        if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts or "\\" in path:
            problems.append(f"Unsafe file path: {path}")
            continue
        path = str(PurePosixPath(path))
        if not allowed(path):
            problems.append(f"These paths are not yours to write: {path}; omit this block")
            continue
        segment = text[match.end():starts[index + 1].start() if index + 1 < len(starts) else len(text)]
        end = _END.search(segment)
        if end is None:
            problems.append(f"Incomplete file block; return complete file: {path}")
            continue
        body = segment[:end.start()]
        fenced = _FENCE.match(body.strip("\n"))
        if fenced:
            body = fenced.group(1)
        files[path] = body.rstrip() + "\n"
    if not starts:
        problems.append("No '=== FILE: path' blocks were found")
    return files, problems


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
