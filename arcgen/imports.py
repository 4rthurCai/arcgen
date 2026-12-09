"""Repair proven shared-library depth mistakes and add missing known helper imports.

Path repair preserves existing module identities, printed code and unresolved business paths.
Only absent app-local targets outside model source roots can be redirected to a known helper."""

import json
import os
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


def add_missing_lib_imports(path: str, body: str, output: Path, *, peers=None) -> str:
    """Supply known helpers only for actual unbound uses; preserve local and literal source."""
    if (not path.startswith('frontend/src/') or not path.endswith(SOURCE) or '/lib/' in path
            or not (output / 'node_modules/typescript').is_dir()
            or not any(symbol in body for symbols in LIB_SYMBOLS.values() for symbol in symbols)):
        return body
    folder = PurePosixPath(path).parent
    modules = {}
    for module, symbols in LIB_SYMBOLS.items():
        if module == "react":
            specifier = "react"
        else:
            target = f"frontend/src/{module}"
            if not any((output / f"{target}{suffix}").is_file() for suffix in SOURCE):
                continue
            specifier = os.path.relpath(target, str(folder))
            specifier = specifier if specifier.startswith(".") else f"./{specifier}"
        modules[specifier] = symbols
    code, result = checks.run(['node', str(Path(__file__).with_name('missing_imports.cjs').resolve())],
        output, timeout=15, input_text=json.dumps({'code': body, 'file': path, 'modules': modules,
            'peers': {name: text for name, text in (peers or {}).items()
                if name.startswith('frontend/src/') and name.endswith(SOURCE) and name != path}}))
    if code:
        return body
    try:
        normalized = json.loads(result)
    except ValueError:
        return body
    return normalized if isinstance(normalized, str) else body
