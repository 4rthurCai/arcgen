"""Repair proven shared-library depth mistakes and add missing known helper imports.

Path repair preserves existing module identities, printed code and unresolved business paths.
Only absent app-local targets outside model source roots can be redirected to a known helper."""

import json
import os
import re
from pathlib import Path, PurePosixPath

from arcgen import checks

SOURCE = (".ts", ".tsx")


def fix_lib_imports(path: str, body: str, output: Path) -> str:
    """Repair known shared-library depth mistakes without replacing an app module's identity."""
    side = path.split("/", 1)[0]
    if (side not in {"frontend", "backend"} or not path.startswith(f'{side}/src/') or not path.endswith(SOURCE)
            or '/lib/' not in body or not (output / 'node_modules/typescript').is_dir()):
        return body
    code, result = checks.run(['node', str(Path(__file__).with_name('import_paths.cjs').resolve())],
        output, timeout=15, input_text=json.dumps({'code': body, 'file': path}))
    if code:
        return body
    try:
        normalized = json.loads(result)
    except ValueError:
        return body
    return normalized if isinstance(normalized, str) else body


# React hooks and lib symbols: a missing import still builds (Vite does not typecheck), then crashes at runtime.
LIB_SYMBOLS = {
    "react": ("useState", "useEffect", "useRef", "useMemo", "useCallback", "useId", "useReducer", "useContext"),
    "lib/router": ("Link", "navigate", "useParams", "useSearchParams", "useLocation"),
    "lib/dialog": ("ModalDialog",),
    "lib/choice": ("ChoiceField",),
    "lib/api": ("api", "useDataVersion"),
    "lib/source-copy": ("uiText",),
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
    if symbol == "uiText":
        return re.search(r"(?<![\w.$])uiText\s*\[", body) is not None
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
