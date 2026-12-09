"""Owned source entries and a staged, non-following checkpoint restore."""

from dataclasses import dataclass, field
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile


EXCLUDED = {'.env', 'node_modules'}


@dataclass(frozen=True)
class Entry:
    data: bytes | str  # A string is a literal symlink target, never target contents.
    mode: int = 0


@dataclass
class Snapshot:
    entries: dict[str, Entry] = field(default_factory=dict)
    blocked: list[str] = field(default_factory=list)

    def files(self):
        return {name: entry.data for name, entry in self.entries.items() if isinstance(entry.data, bytes)}


class RestoreError(RuntimeError):
    def __init__(self, message, *, preserved=True, backup=None):
        super().__init__(message)
        self.preserved, self.backup = preserved, backup


def _ancestors(root, path):
    """Lexical parents, shallow first, without inspecting a link target."""
    return [root.joinpath(*path.relative_to(root).parts[:n])
            for n in range(1, len(path.relative_to(root).parts))]


def capture(root, roots, writable):
    result = Snapshot()
    def fail(error):
        raise error
    for prefix in roots:
        folder = root / prefix
        if any(p.is_symlink() or p.exists() and not p.is_dir()
               for p in [*_ancestors(root, folder), folder]):
            result.blocked.append(f'{prefix}: source root or parent is not a plain directory')
            continue
        if not folder.exists():
            continue
        for directory, dirs, files in os.walk(folder, followlinks=False, onerror=fail):
            base = Path(directory)
            links = [name for name in dirs if (base / name).is_symlink()]
            dirs[:] = [name for name in dirs if name not in EXCLUDED and name not in links]
            for name in files + links:
                path = base / name
                relative = path.relative_to(root).as_posix()
                if EXCLUDED.intersection(PurePosixPath(relative).parts) or not writable(relative):
                    continue
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    result.entries[relative] = Entry(os.readlink(path))
                elif stat.S_ISREG(mode):
                    result.entries[relative] = Entry(path.read_bytes(), stat.S_IMODE(mode))
                else:
                    result.blocked.append(f'{relative}: unsupported source entry')
    return result


def restore(root, saved, current, roots, writable, protected=()):
    """Stage changed entries; refuse protected blockers before moving any app file.

    This is not a cross-process filesystem transaction. A failed rollback retains
    its private backup and explicitly leaves the resulting app unverified.
    """
    if saved.blocked or current.blocked:
        raise RestoreError('; '.join((saved.blocked + current.blocked)[:3]))
    changed = {name for name in saved.entries.keys() | current.entries.keys()
               if saved.entries.get(name) != current.entries.get(name)}
    remove = {name for name in changed if name in current.entries}
    install = {name for name in changed if name in saved.entries}
    directories = {}

    def allowed(name):
        path = PurePosixPath(name)
        return (not path.is_absolute() and '..' not in path.parts and '\\' not in name
                and str(path) == name and not EXCLUDED.intersection(path.parts) and writable(name))

    def directory_blocker(path):
        # Inspect even excluded/unowned children: none may be removed with the directory.
        for child in path.iterdir():
            name = child.relative_to(root).as_posix()
            if EXCLUDED.intersection(child.relative_to(root).parts):
                raise RestoreError(f'{name}: protected directory content blocks restoration')
            if child.is_symlink() or not child.is_dir():
                if name not in remove:
                    raise RestoreError(f'{name}: unowned directory content blocks restoration')
            else:
                if not allowed(name):
                    raise RestoreError(f'{name}: unowned directory blocks restoration')
                directory_blocker(child)
        directories[path] = stat.S_IMODE(path.stat().st_mode)

    def check_link(name):
        # Resolve components against the checkpoint, not the current disk. In particular,
        # a link component must expand before a later '..' is interpreted.
        folders = {str(parent) for path in (*saved.entries, *protected)
                   for parent in PurePosixPath(path).parents if str(parent) != '.'}
        todo = list(PurePosixPath(name).parent.parts) + list(PurePosixPath(saved.entries[name].data).parts)
        parts, expanded = [], 0
        while todo:
            component = todo.pop(0)
            if component == '..':
                if not parts:
                    raise RestoreError(f'{name}: checkpoint link target escapes app source')
                parts.pop()
                continue
            if component in ('/', *EXCLUDED) or '\\' in component:
                raise RestoreError(f'{name}: checkpoint link target is not owned app source')
            parts.append(component)
            target = '/'.join(parts)
            entry = saved.entries.get(target)
            if entry and isinstance(entry.data, str):
                expanded += 1
                if expanded > 40:
                    raise RestoreError(f'{name}: checkpoint link target cannot be resolved')
                parts.pop()
                todo = list(PurePosixPath(entry.data).parts) + todo
            elif todo and target not in folders:
                raise RestoreError(f'{name}: checkpoint link target traverses an unknown directory')
        target = '/'.join(parts)
        if (not allowed(target) or target not in saved.entries and target not in folders
                or any(p == target or p.startswith(target + '/') for p in protected)):
            raise RestoreError(f'{name}: checkpoint link target is not owned app source')

    for name in sorted(changed):
        if not allowed(name):
            raise RestoreError(f'{name}: checkpoint path is not writable')
        target = root / name
        displaced_parent = False
        for parent in _ancestors(root, target):
            relative = parent.relative_to(root).as_posix()
            if parent.is_symlink() or parent.exists() and not parent.is_dir():
                if relative not in remove:
                    raise RestoreError(f'{relative}: parent blocks restoration')
                displaced_parent = True
                break  # Never inspect descendants through the link/file being moved away.
        if not displaced_parent and name in install and not target.is_symlink() and target.is_dir():
            directory_blocker(target)
    for name, entry in saved.entries.items():
        if isinstance(entry.data, str):
            check_link(name)
    if not changed:
        return

    private = root / '.arcgen/agent'
    for path in [*_ancestors(root, private), private]:
        if path.is_symlink() or path.exists() and not path.is_dir():
            raise RestoreError('Private restore directory is unavailable')
    private.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='restore-', dir=private))
    moved, installed, removed_dirs, created_dirs = [], [], [], []
    preserve_backup = False

    def parents(path):
        for parent in _ancestors(root, path):
            if parent.is_symlink():
                raise OSError(f'Parent changed to a symlink: {parent.relative_to(root)}')
            if not parent.exists():
                created_dirs.append(parent)
                parent.mkdir()
            elif not parent.is_dir():
                raise OSError(f'Parent is not a directory: {parent.relative_to(root)}')

    try:
        # Allocation/write failures here leave every application entry intact.
        for name in sorted(install):
            entry, path = saved.entries[name], stage / 'new' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(entry.data, str):
                path.symlink_to(entry.data)
            else:
                path.write_bytes(entry.data)
                path.chmod(entry.mode)
        for name in sorted(remove):
            backup = stage / 'old' / name
            backup.parent.mkdir(parents=True, exist_ok=True)
            parents(root / name)
            moved.append(name)
            os.replace(root / name, backup)
        for path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            removed_dirs.append(path)
            path.rmdir()
        for name in sorted(install):
            parents(root / name)
            installed.append(name)
            os.replace(stage / 'new' / name, root / name)
        if capture(root, roots, writable) != saved:
            raise OSError('Restored source entries do not match the checkpoint')
    except BaseException as error:
        # An interrupt must never fall through to deleting the only copy of moved files.
        preserve_backup = True
        try:
            for name in reversed(installed):
                pending = stage / 'new' / name
                if pending.is_symlink() or pending.exists():
                    continue  # Installation did not happen, including an interrupt before rename.
                parents(root / name)
                (root / name).unlink()
            for path in reversed(created_dirs):
                if path.is_symlink() or path.exists():
                    path.rmdir()
            created_dirs.clear()
            for path in reversed(removed_dirs):
                if path.is_symlink():
                    raise OSError('Directory changed during rollback')
                if not path.exists():
                    path.mkdir(mode=directories[path])
                if not path.is_dir():
                    raise OSError('Directory changed during rollback')
                path.chmod(directories[path])
            for name in moved:
                backup = stage / 'old' / name
                if not backup.is_symlink() and not backup.exists():
                    continue  # The move was attempted but did not happen.
                parents(root / name)
                os.replace(backup, root / name)
            if capture(root, roots, writable) != current:
                raise OSError('Rollback did not restore the current source entries')
            if any((stage / 'old' / name).is_symlink() or (stage / 'old' / name).exists() for name in moved):
                raise OSError('Unrestored backup entries remain')
        except BaseException as rollback:
            if not isinstance(error, Exception) or not isinstance(rollback, Exception):
                interrupted = error if not isinstance(error, Exception) else rollback
                interrupted.add_note(f'Restore rollback incomplete; backup retained at {stage.relative_to(root)}')
                interrupted.restore_backup = stage.relative_to(root).as_posix()
                raise interrupted
            raise RestoreError(f'{type(error).__name__}; rollback failed: {type(rollback).__name__}',
                               preserved=False, backup=stage.relative_to(root).as_posix()) from error
        preserve_backup = False
        if not isinstance(error, Exception):
            raise
        raise RestoreError(f'{type(error).__name__}: {error}; current entries preserved') from error
    finally:
        if not preserve_backup:
            shutil.rmtree(stage, ignore_errors=True)
