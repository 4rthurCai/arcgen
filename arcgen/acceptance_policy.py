"""Source-only author call checks; never load or execute an authored module."""

import json
from pathlib import Path
import re

from arcgen import checks


LEGACY_PATTERN = (r'\b(?:require|import|fetch|eval)\s*\(|\.(?:request|evaluate|waitForTimeout|setTimeout)\b'
    r'|test\.(?:skip|fixme|only|fail|setTimeout)\b')


class InvalidSyntax(ValueError):
    """The parser rejected a draft, rather than approving a subset of its syntax."""


def findings(output, text, app_install=None):
    if app_install is not None:
        app_install.result()
    if not (output / 'node_modules/typescript').is_dir():
        # Retain the old conservative text check before dependencies are available.
        # This fallback does not establish AST evidence or replace compilation/listing.
        return [{'start': m.start(), 'end': m.end(), 'label': m[0]} for m in re.finditer(LEGACY_PATTERN, text)]
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve()),
        '--author-policy'], output, timeout=15, input_text=text)
    if code == 2:
        raise InvalidSyntax('Could not parse the authored module: ' + result.strip()[:300])
    if code:
        raise ValueError('Could not verify the authored module UI-only calls: parser unavailable.')
    return json.loads(result)
