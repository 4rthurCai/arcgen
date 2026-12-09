"""One complete, unpublished model write; never an application snapshot or test artifact."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import secrets
import stat

MAX_BYTES = 128 * 1024


def fingerprint(path: Path) -> str | None:
    """Keep absent different from empty, and preserve byte-level change detection."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError('Rejected-write base is not a regular file.')
        digest = hashlib.sha256()
        for chunk in iter(lambda: os.read(descriptor, 65536), b''):
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class RejectedWrite:
    path: str
    content: str
    base: str | None
    token: str

    @classmethod
    def capture(cls, path: str, target: Path, content: str):
        try:
            if len(content.encode('utf-8')) > MAX_BYTES:
                return None
            base = fingerprint(target)
        except (OSError, UnicodeError):
            # Retention is optional; preserve the original interop diagnosis.
            return None
        return cls(path, content, base, secrets.token_hex(8))

    def summary(self):
        return {'path': self.path, 'draft': self.token, 'published': False}

    def note(self):
        return (f'\nComplete rejected write retained in session memory, not on disk: {self.path}. '
            f'To correct that version use edit_file with this path, one exact old/new replacement '
            f'and draft="{self.token}". Normal write checks still apply. Only the latest rejected '
            'write is retained; another write, shell, restore or phase end invalidates it.')
