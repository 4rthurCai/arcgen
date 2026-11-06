"""Point relative imports of compiler-owned `src/lib/*` files at their real location.

A module that moves code between pages/ and components/ often keeps the old `../../lib/router` depth;
tsc then fails on every such file. The lib files exist before generation, so the fix is mechanical."""

import os
import re
from pathlib import Path, PurePosixPath

SPECIFIER = re.compile(r"""(\bfrom\s+|\bimport\s*\(\s*|\bimport\s+)(['"])(\.{1,2}/[^'"]+)\2""")
LIB = re.compile(r"(?:^|/)lib/([A-Za-z_][\w-]*)(?:\.(?:js|ts|tsx|jsx))?$")
SOURCE = (".ts", ".tsx")


def fix_lib_imports(path: str, body: str, output: Path) -> str:
    """Return `body` with wrong-depth lib imports corrected; other imports are left alone."""
    side = path.split("/", 1)[0]
    if side not in {"frontend", "backend"} or not path.endswith(SOURCE):
        return body
    folder = PurePosixPath(path).parent

    def replace(match: re.Match) -> str:
        specifier = match.group(3)
        lib = LIB.search(specifier)
        if not lib:
            return match.group(0)
        target = f"{side}/src/lib/{lib.group(1)}"
        if not any((output / f"{target}{suffix}").is_file() for suffix in SOURCE):
            return match.group(0)
        stem = re.sub(r"\.(?:js|ts|tsx|jsx)$", "", specifier)
        if os.path.normpath(str(folder / stem)) == target:
            return match.group(0)
        relative = os.path.relpath(target, str(folder))
        relative = relative if relative.startswith(".") else f"./{relative}"
        return f"{match.group(1)}{match.group(2)}{relative}{'.js' if side == 'backend' else ''}{match.group(2)}"

    return SPECIFIER.sub(replace, body)
