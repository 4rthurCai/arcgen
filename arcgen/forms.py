"""Apply the shared JSX form defaults without rewriting source literals or comments."""

import json
from pathlib import Path
import re

from arcgen import checks


def add_no_validate(path: str, body: str, output: Path | None = None) -> str:
    """Normalize real forms/password inputs; Vite supplies the same defaults after installation."""
    if (not path.startswith('frontend/') or not path.endswith(('.tsx', '.jsx'))
            or not re.search(r'<(?:form|input)(?=[\s/>])', body)
            or output is None or not (output / 'node_modules/typescript').is_dir()):
        return body
    code, result = checks.run(['node', str(Path(__file__).with_name('form_normalize.cjs').resolve())],
        output, timeout=15, input_text=json.dumps({'code': body, 'file': path}))
    if code:
        return body
    try:
        normalized = json.loads(result)
    except ValueError:
        return body
    return normalized if isinstance(normalized, str) else body
