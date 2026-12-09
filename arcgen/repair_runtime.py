"""An explicitly supplied historical runtime for local cold-repair measurements.

Names come from the verified origin compiler, bytes from the verified app. This
does not discover ownership from the current template or migrate an application.
"""

from dataclasses import dataclass, field
from functools import wraps
import os
from pathlib import PurePosixPath
import stat
import tempfile

from arcgen.source_snapshot import Entry


class IntegrityError(RuntimeError):
    """Fatal to this measurement, even if a later command could repair the file."""


def guarded(method):
    @wraps(method)
    def call(state, *args, **kwargs):
        runtime = getattr(state, 'runtime', None)
        if runtime is not None:
            runtime.verify(state.output)
        try:
            return method(state, *args, **kwargs)
        finally:
            if runtime is not None:
                runtime.verify(state.output)
    return call


def _name(value):
    if not isinstance(value, str):
        raise ValueError('Invalid historical runtime path')
    path = PurePosixPath(value)
    if (not isinstance(value, str) or not value or str(path) != value or path.is_absolute()
            or '..' in path.parts or '\\' in value or any(
                part in ('.arcgen', '.scratch', 'node_modules', '.git') or part.startswith('.env')
                for part in path.parts)):
        raise ValueError('Invalid historical runtime path')
    return value


def _path(root, name):
    path = root / name
    # A model command may have replaced a parent with a link. Never inspect its
    # target, and do not remove a directory of unknown application files.
    for parent in reversed(path.parents):
        if parent == root or root not in parent.parents:
            continue
        if parent.is_symlink() or parent.exists() and not parent.is_dir():
            raise RuntimeError('Historical runtime parent is not a plain directory: ' + name)
    return path


def _entry(root, name):
    path = _path(root, name)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        return False  # A link/directory is not the original regular file.
    return Entry(path.read_bytes(), stat.S_IMODE(mode))


@dataclass
class Runtime:
    fixed: dict[str, Entry | None]
    starters: dict[str, str]
    required: frozenset[str]
    fault: str | None = field(default=None, init=False)

    @classmethod
    def capture(cls, output, names, starters, required):
        """Capture only the caller's verified historical inventory; do not write."""
        if (not isinstance(names, list) or not names or len(set(names)) != len(names)
                or not isinstance(starters, dict) or not set(required) <= starters.keys()):
            raise ValueError('Invalid historical runtime inventory')
        for name in [*names, *starters, *required]:
            _name(name)
        if any(not isinstance(text, str) for text in starters.values()):
            raise ValueError('Historical starter content must be text')
        fixed = {name: _entry(output, name) for name in names}
        if any(value is False for value in fixed.values()):
            raise ValueError('Historical runtime must contain only regular files or absent paths')
        return cls(fixed, dict(starters), frozenset(required))

    def changed(self, output):
        return [name for name, original in self.fixed.items() if _entry(output, name) != original]

    def verify(self, output):
        if self.fault:
            raise IntegrityError(self.fault)
        try:
            if changed := self.changed(output):
                raise RuntimeError('Historical runtime changed: ' + ', '.join(changed[:8]))
        except Exception as error:
            self.fault = str(error)
            raise IntegrityError(self.fault) from error

    def protects(self, name):
        return any(name == fixed or name.startswith(fixed + '/') or fixed.startswith(name + '/')
                   for fixed in self.fixed)

    def restore(self, output):
        if self.fault:
            raise IntegrityError(self.fault)
        try:
            return self._restore(output)
        except Exception as error:
            self.fault = str(error)
            raise IntegrityError(self.fault) from error

    def _restore(self, output):
        changed = self.changed(output)
        # Preflight every conflict before replacing any fixed file. A nonempty
        # directory is left intact and the measurement must refuse to freeze it.
        for name in changed:
            path = _path(output, name)
            if not path.is_symlink() and path.is_dir() and any(path.iterdir()):
                raise RuntimeError('Directory blocks historical runtime restoration: ' + name)
        for name in changed:
            path, original = _path(output, name), self.fixed[name]
            if not path.is_symlink() and path.is_dir():
                path.rmdir()
            if original is None:
                path.unlink(missing_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix='.runtime-', dir=path.parent)
            try:
                with os.fdopen(descriptor, 'wb') as target:
                    target.write(original.data)
                    os.fchmod(target.fileno(), original.mode)
                os.replace(temporary, path)  # Replace a leaf symlink without following it.
            finally:
                if os.path.lexists(temporary):
                    os.unlink(temporary)
        self.verify(output)
        return changed

    def instructions(self):
        names = '\n'.join(name for name, value in self.fixed.items() if value is not None
                          and name.startswith(('frontend/src/', 'backend/src/')))
        return ('You are repairing an existing full-stack application in a new session. Its original '
            'runtime is preserved; it has not been upgraded to the current compiler template. '
            'Read existing library implementations before introducing calls, including helpers mentioned '
            'in generic guidance. Actual exports and signatures take precedence. Do not assume an absent '
            'helper exists. Implement missing application behavior in model-owned files.\n'
            'Existing read-only runtime source:\n' + names)
