"""Session-only evidence that an empty seed starter was explicitly authored."""

import hashlib
import json

from arcgen import requirements


SEED = 'backend/src/db/tables/seed.json'


class EmptySeed:
    def __init__(self, output, tree, enabled, decision=None):
        self.path, self.enabled = output / SEED, enabled
        self.source = hashlib.sha256(requirements.render(tree).encode()).digest() if enabled else b''
        self.decision = decision if enabled and isinstance(decision, str) else None
        self.best = self.export()

    def _signature(self, raw):
        return hashlib.sha256(self.source + raw).hexdigest()

    def invalidate(self, path):
        if path == SEED:
            self.decision = None

    def written(self, path, raw):
        if not self.enabled or path != SEED:
            return False
        try:
            empty = json.loads(raw) == []
        except (ValueError, UnicodeError):
            empty = False
        previous = self.decision
        self.decision = self._signature(raw) if empty else None
        return self.decision is not None and self.decision != previous

    def complete(self, path, raw):
        return self.enabled and path == SEED and self.decision == self._signature(raw)

    def export(self):
        try:
            raw = self.path.read_bytes()
        except OSError:
            raw = b''
        if not self.complete(SEED, raw):
            self.decision = None
        return self.decision

    def checkpoint(self):
        self.best = self.export()

    def restore(self):
        self.decision = self.best
        self.export()
