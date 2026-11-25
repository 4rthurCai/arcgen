"""Reuse a checked part of one authored module, preserving its preamble and test order."""

import json
from pathlib import Path
import re

from arcgen import checks


class ScopedRetry(Exception):
    def __init__(self, original, kept, pending, error):
        super().__init__(str(error))
        self.original, self.kept, self.pending = original, kept, pending
        self.reused = list(kept)

    def merge(self, parts, ids, usable, save):
        if not parts:
            raise ValueError('Expected literal top-level test declarations.')
        bodies = parts['bodies']
        if not bodies.keys() <= set(ids):
            raise ValueError('Replacement contains an unassigned scenario.')
        original = self.original
        same_imports = parts['importsOnly'] and all(item in original['imports'] for item in parts['imports'])
        if not same_imports and parts['header'].strip() != original['header'].strip():
            if set(bodies) != set(ids):
                raise ValueError('The replacement changed the shared preamble.')
            save(parts['header'], {sid: bodies[sid] for sid in ids})
            self.reused = []
            return list(ids)
        fixes = usable(original['header'], {sid: bodies[sid] for sid in self.pending if sid in bodies})
        if not fixes:
            raise ValueError('No requested correction passed source checks.')
        merged = {**self.kept, **fixes}
        ordered = {sid: merged[sid] for sid in ids if sid in merged}
        return list(save_subset(original['header'], ordered, fixes, save))


class TestTypeError(ValueError):
    def __init__(self, output, path, source, diagnostics, *, problem='Incomplete standalone test module'):
        super().__init__(problem + ': ' + diagnostics[-800:])
        matches = [m for line in diagnostics.splitlines() if (m := checks.TSC_LINE.match(line.strip()))
            and (output / m['path']).resolve() == path.resolve()]
        parts = split(output, source) if matches else None
        points = [[int(m['line']), int(m['col'])] for m in matches]
        self.affected = {sid for sid, start, end in (parts or {}).get('ranges', ())
            if any(start <= point < end for point in points)}


def split(output, text):
    if not (output / 'node_modules/typescript').is_dir():
        return None
    text = re.sub(r'^\x60\x60\x60(?:typescript|ts)?\s*|\s*\x60\x60\x60$', '', text)
    code, result = checks.run(['node', str(Path(__file__).with_name('acceptance_parts.cjs').resolve())],
        output, timeout=15, input_text=text)
    if code:
        return None
    try:
        parts = json.loads(result)
    except ValueError:
        return None
    parts['bodies'] = dict(parts['bodies'])
    return parts


def save_subset(header, bodies, candidates, save):
    """Allow one local recheck for diagnostics inside specific new test declarations."""
    try:
        save(header, bodies)
    except TestTypeError as error:
        if not error.affected or not error.affected < candidates.keys():
            raise
        bodies = {sid: body for sid, body in bodies.items() if sid not in error.affected}
        save(header, bodies)
    return bodies
