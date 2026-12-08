"""Bounded author validation evidence, kept outside the application session."""

import hashlib

from arcgen import log


class ValidationNotes:
    def __init__(self, group, assigned, limit=32):
        self.group, self.limit = self.bounded(group, 160), limit
        self.assigned = set(assigned)
        self.seen = set()
        self.limited = False

    @staticmethod
    def bounded(value, limit):
        return log.one_line(log.scrub(value), limit).encode('utf-8', errors='replace').decode('utf-8')

    @staticmethod
    def emit(event, **fields):
        try:
            log.record(event, **fields)
        except (OSError, UnicodeError):
            pass  # Observability must not replace a validation error or discard valid siblings.

    def record(self, stage, text, scenarios, reason):
        # A rejected candidate may be corrected later. Neither its IDs nor this
        # event establish which scenarios remain unlisted in the final suite.
        selected = tuple(dict.fromkeys(scenarios))
        known = [sid for sid in selected if sid in self.assigned]
        ids = tuple(self.bounded(sid, 160) for sid in known[:8])
        digest = hashlib.sha256(text.encode('utf-8', errors='surrogatepass')).hexdigest()
        reason = self.bounded(reason, 600)
        unknown, omitted = len(selected) - len(known), max(0, len(known) - len(ids))
        truncated = any(label != sid for label, sid in zip(ids, known))
        key = stage, digest, ids, reason, unknown, omitted, truncated
        if key in self.seen:
            return
        if len(self.seen) >= self.limit:
            if not self.limited:
                self.emit('acceptance_validation_limit', group=self.group, limit=self.limit)
                self.limited = True
            return
        self.seen.add(key)
        self.emit('acceptance_validation', group=self.group, stage=stage,
            candidate_sha256=digest, candidate_chars=len(text), scenarios=list(ids), reason=reason,
            **({'unassigned_count': unknown} if unknown else {}),
            **({'omitted_scenario_count': omitted} if omitted else {}),
            **({'scenario_labels_shortened': True} if truncated else {}))
