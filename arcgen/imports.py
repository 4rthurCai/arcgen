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


# Symbols of React and the compiler-owned frontend libs. A page that renders <Link> or calls navigate()
# without importing it still builds (Vite does not typecheck) and then crashes at runtime: full ctrip
# 809c8f847104 lost every contacts scenario (5 tests) to a ContactsPage whose <Link> had no import.
LIB_SYMBOLS = {
    "react": ("useState", "useEffect", "useRef", "useMemo", "useCallback", "useId", "useReducer", "useContext"),
    "lib/router": ("Link", "navigate", "useParams", "useSearchParams", "useLocation"),
    "lib/api": ("api", "useDataVersion"),
    "lib/session": ("useSession",),
}
IMPORT = re.compile(r"""^import\s+(type\s+)?([^'";]*?)\s*from\s*(['"])([^'"]+)\3;?[ \t]*$""", re.M)


def _local_names(clause: str) -> set[str]:
    names = set()
    braces = re.search(r"\{([^}]*)\}", clause)
    for item in (braces.group(1).split(",") if braces else []):
        item = re.sub(r"^\s*type\s+", "", item).strip()
        if item:
            names.add(item.split(" as ")[-1].strip())
    head = re.sub(r"\{[^}]*\}", "", clause).strip().strip(",").strip()
    if head.startswith("* as "):
        names.add(head[5:].strip())
    elif head:
        names.add(head.split(",")[0].strip())
    return names


def _used(symbol: str, body: str) -> bool:
    if symbol[0].isupper():
        return re.search(rf"<{symbol}[\s/>]", body) is not None
    return re.search(rf"(?<![\w.$]){symbol}\s*(?:<[^()]*>)?\(", body) is not None


def _declared(symbol: str, body: str) -> bool:
    return re.search(rf"\b(?:function|const|let|var|class)\s+{symbol}\b", body) is not None


def add_missing_lib_imports(path: str, body: str, output: Path) -> str:
    """Return `body` with imports added for React hooks and lib symbols it uses but never imports."""
    if not (path.startswith("frontend/src/") and path.endswith((".tsx", ".ts"))) or "/lib/" in path:
        return body
    folder = PurePosixPath(path).parent
    imported = set().union(*(_local_names(m.group(2)) for m in IMPORT.finditer(body)))
    additions = []
    for module, symbols in LIB_SYMBOLS.items():
        missing = [s for s in symbols if s not in imported and not _declared(s, body) and _used(s, body)]
        if not missing:
            continue
        if module == "react":
            specifier = "react"
        else:
            target = f"frontend/src/{module}"
            if not any((output / f"{target}{suffix}").is_file() for suffix in SOURCE):
                continue
            specifier = os.path.relpath(target, str(folder))
            specifier = specifier if specifier.startswith(".") else f"./{specifier}"
        existing = next((m for m in IMPORT.finditer(body) if not m.group(1) and "{" in m.group(2)
            and (m.group(4) == specifier or (module != "react" and m.group(4).endswith(module)))), None)
        if existing:
            clause = existing.group(2)
            merged = re.sub(r"\{([^}]*)\}", lambda b: "{ " + ", ".join(
                [n.strip() for n in b.group(1).split(",") if n.strip()] + missing) + " }", clause, count=1)
            body = body[:existing.start(2)] + merged + body[existing.end(2):]
        else:
            additions.append(f'import {{ {", ".join(missing)} }} from "{specifier}";')
    if additions:
        last = None
        for last in IMPORT.finditer(body):
            pass
        at = last.end() if last else 0
        text = "\n".join(additions)
        body = body[:at] + ("\n" if last else "") + text + ("" if last else "\n") + body[at:]
    return body
