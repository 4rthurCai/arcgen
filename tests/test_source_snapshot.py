"""Real filesystem recovery, without model calls or benchmark data."""

import os
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arcgen import acceptance, free_scaffold, source_snapshot
from arcgen.agent_tools import Tools
from arcgen.requirements import Requirement, Tree


def result(passed=5):
    return {'exit': 0 if passed == 5 else 1, 'passed': passed, 'total': 5,
            'tests': {f'S{i} record': {'passed': i < passed} for i in range(5)}}


class SourceSnapshotTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='arc-source-restore-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / 'app'
        shutil.copytree(free_scaffold.TEMPLATE, self.out)
        self.tree = Tree('R', {'R': Requirement('R', 'Records', '', None,
            scenarios=[{'id':f'S{i}', 'steps':[]} for i in range(5)])})
        self.spec = free_scaffold.spec(self.tree)

    def file(self, name, content=b'original\r\n', mode=0o644):
        path = self.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        path.chmod(mode)
        return path

    def state(self):
        return Tools(self.out, self.spec, self.tree, result(), lambda:1000)

    def test_file_to_directory_and_directory_to_file_restore_bytes_and_modes(self):
        for directory in (False, True):
            with self.subTest(directory=directory):
                name = 'frontend/public/handbook' + ('/index.html' if directory else '')
                self.file(name, b'original\r\n', 0o755)
                state = self.state()
                if directory:
                    command = "rm frontend/public/handbook/index.html && rmdir frontend/public/handbook && printf current > frontend/public/handbook"
                else:
                    command = "rm frontend/public/handbook && mkdir frontend/public/handbook && printf current > frontend/public/handbook/index.html"
                self.assertTrue(state.shell(command).startswith('exit 0'))
                self.assertTrue(state.restore())
                self.assertEqual(state.source_state(), state.best_source)
                self.assertEqual((self.out / name).read_bytes(), b'original\r\n')
                self.assertEqual(stat.S_IMODE((self.out / name).stat().st_mode), 0o755)
                self.assertIsNone(state.full_revision)
                self.assertTrue(state.dirty)
                (self.out / name).unlink()
                if directory:
                    (self.out / 'frontend/public/handbook').rmdir()

    def test_added_replaced_and_saved_links_restore_without_touching_targets(self):
        data = self.file('frontend/public/data.txt', b'checkpoint')
        alias = self.out / 'frontend/public/alias.txt'
        alias.symlink_to('data.txt')
        state = self.state()
        outside = self.root / 'outside.txt'
        outside.write_bytes(b'outside sentinel')
        data.unlink()
        data.symlink_to(outside)
        alias.unlink()
        alias.symlink_to('new.txt')
        self.file('frontend/public/new.txt', b'later')
        extra = self.out / 'frontend/public/later-link.txt'
        extra.symlink_to(outside)
        read = Path.read_bytes
        def guarded(path):
            self.assertNotEqual(path, outside, 'restore must never read a link target')
            return read(path)
        with patch.object(Path, 'read_bytes', guarded):
            self.assertTrue(state.restore())
        self.assertFalse(data.is_symlink())
        self.assertEqual(data.read_bytes(), b'checkpoint')
        self.assertEqual(os.readlink(alias), 'data.txt')
        self.assertFalse(extra.is_symlink())
        self.assertFalse((self.out / 'frontend/public/new.txt').exists())
        self.assertEqual(outside.read_bytes(), b'outside sentinel')
        self.assertEqual(state.source_state(), state.best_source)

    def test_mode_and_link_only_shell_changes_invalidate_source_revision(self):
        self.file('frontend/public/tool.sh', b'printf ready\n')
        state = self.state()
        for command in ('chmod +x frontend/public/tool.sh',
                        'ln -s tool.sh frontend/public/alias.sh'):
            with self.subTest(command=command):
                revision = state.revision
                self.assertTrue(state.shell(command).startswith('exit 0'))
                self.assertEqual(state.revision, revision + 1)
                self.assertTrue(state.dirty)
                self.assertTrue(state.restore())
                self.assertEqual(state.source_state(), state.best_source)

    def test_unreadable_source_does_not_escape_the_restore_error_boundary(self):
        self.file('frontend/public/data.txt')
        state = self.state()
        with patch.object(state, 'source_state', side_effect=PermissionError('unreadable source')):
            self.assertFalse(state.checkpoint_unchanged())
            self.assertFalse(state.restore())
        self.assertEqual(state.restore_error, {'message':'unreadable source', 'current_preserved':True})
        self.assertEqual(state.revision, 0)

    def test_identical_owned_links_do_not_create_a_new_revision(self):
        self.file('frontend/public/data.txt')
        (self.out / 'frontend/public/alias.txt').symlink_to('data.txt')
        state = self.state()
        with patch('arcgen.source_snapshot.tempfile.mkdtemp', side_effect=AssertionError('No writes expected')):
            self.assertTrue(state.checkpoint_unchanged())
            self.assertFalse(state.restore())
        self.assertIsNone(state.restore_error)
        self.assertEqual(state.revision, 0)

    def test_protected_directory_blocker_preserves_current_score_and_entries(self):
        path = self.file('frontend/public/handbook')
        state = self.state()
        path.unlink()
        self.file('frontend/public/handbook/index.html', b'current')
        protected = self.file('frontend/public/handbook/.env', b'local sentinel')
        current = state.source_state()
        state.dirty = True
        state.revision += 1
        with patch.object(acceptance, 'run', return_value=result(1)):
            message = state.run_tests()
        self.assertIn('restoration failed', message)
        self.assertNotIn('was restored', message)
        self.assertEqual(state.source_state(), current)
        self.assertEqual(protected.read_bytes(), b'local sentinel')
        self.assertTrue(state.restore_error['current_preserved'])
        self.assertEqual(state.reverts, 0)
        self.assertFalse(state.history[-1]['reverted'])
        self.assertEqual(state.test_evidence()['final']['passed'], 1)
        self.assertEqual(state.latest['passed'], 1)
        self.assertEqual(state.best_score, 5)

    def test_source_root_and_parent_links_refuse_before_any_changes(self):
        self.file('frontend/public/data.txt')
        state = self.state()
        moved = self.out / 'public-original'
        public = self.out / 'frontend/public'
        public.rename(moved)
        public.symlink_to(moved, target_is_directory=True)
        before = (moved / 'data.txt').read_bytes()
        self.assertFalse(state.restore())
        self.assertTrue(public.is_symlink())
        self.assertEqual((moved / 'data.txt').read_bytes(), before)
        self.assertTrue(state.restore_error['current_preserved'])

    def test_checkpoint_links_cannot_target_hidden_external_or_fixed_data(self):
        for target in ('../../.arcgen', '../src/lib/api.ts', '../src/lib', str(self.root / 'outside')):
            with self.subTest(target=target):
                alias = self.out / 'frontend/public/alias'
                alias.parent.mkdir(parents=True, exist_ok=True)
                alias.symlink_to(target)
                state = self.state()
                before = state.source_state()
                self.assertFalse(state.restore())
                self.assertIn('link target', state.restore_error['message'])
                self.assertEqual(state.source_state(), before)
                alias.unlink()

    def test_checkpoint_link_resolution_expands_links_before_parent_traversal(self):
        self.file('frontend/src/inset/item.txt')
        public = self.out / 'frontend/public'
        public.mkdir(parents=True, exist_ok=True)
        (public / 'linkdir').symlink_to('../src/inset')
        alias = public / 'alias'
        alias.symlink_to('linkdir/../lib/router.tsx')
        state = self.state()
        self.assertFalse(state.restore())
        self.assertIn('link target', state.restore_error['message'])
        # A completely owned chain is restorable, without consulting its disk target.
        alias.unlink()
        alias.symlink_to('linkdir/item.txt')
        state = self.state()
        alias.unlink()
        self.assertTrue(state.restore())
        self.assertEqual(os.readlink(alias), 'linkdir/item.txt')

    def test_owned_link_blocking_a_saved_directory_is_moved_without_following_it(self):
        guide = self.file('frontend/public/guide/index.html').parent
        other = self.file('frontend/public/other/data.txt', b'untouched')
        state = self.state()
        (guide / 'index.html').unlink()
        guide.rmdir()
        guide.symlink_to('other', target_is_directory=True)
        self.assertTrue(state.restore())
        self.assertFalse(guide.is_symlink())
        self.assertEqual((guide / 'index.html').read_bytes(), b'original\r\n')
        self.assertEqual(other.read_bytes(), b'untouched')

    def test_io_failure_recovers_current_types_bytes_and_modes(self):
        self.file('frontend/public/a.txt', b'old a')
        self.file('frontend/public/b.txt', b'old b')
        state = self.state()
        self.file('frontend/public/a.txt', b'current a', 0o751)
        self.file('frontend/public/b.txt', b'current b', 0o640)
        current = state.source_state()
        original = os.replace
        for failure in ('second_backup', 'second_install'):
            counts = {'backup':0, 'install':0}
            def replace(src, dst):
                key = 'install' if '/new/' in str(src) else 'backup' if '/old/' in str(dst) else None
                if key:
                    counts[key] += 1
                    if (key == 'backup' and failure == 'second_backup'
                            or key == 'install' and failure == 'second_install') and counts[key] == 2:
                        raise OSError('injected move failure')
                return original(src, dst)
            with self.subTest(failure=failure), patch.object(source_snapshot.os, 'replace', side_effect=replace):
                self.assertFalse(state.restore())
            self.assertTrue(state.restore_error['current_preserved'])
            self.assertEqual(state.source_state(), current)
            self.assertEqual(list((self.out / '.arcgen/agent').glob('restore-*')), [])

    def test_failed_rollback_keeps_backup_and_invalidates_current_evidence(self):
        self.file('frontend/public/a.txt', b'old a')
        self.file('frontend/public/b.txt', b'old b')
        state = self.state()
        self.file('frontend/public/a.txt', b'current a')
        self.file('frontend/public/b.txt', b'current b')
        original = os.replace
        def replace(src, dst):
            if ('/new/' in str(src) and str(src).endswith('/b.txt')) or '/old/' in str(src):
                raise OSError('injected rollback failure')
            return original(src, dst)
        with patch.object(source_snapshot.os, 'replace', side_effect=replace):
            self.assertFalse(state.restore())
        self.assertFalse(state.restore_error['current_preserved'])
        backup = self.out / state.restore_error['backup']
        self.assertEqual((backup / 'old/frontend/public/a.txt').read_bytes(), b'current a')
        self.assertEqual((backup / 'old/frontend/public/b.txt').read_bytes(), b'current b')
        self.assertEqual(state.test_evidence()['final']['status'], 'unverified')
        self.assertIsNone(state.full_revision)
        self.assertTrue(state.dirty)

    def test_interrupt_recovers_current_or_preserves_its_only_backup(self):
        self.file('frontend/public/a.txt', b'old a')
        self.file('frontend/public/b.txt', b'old b')
        state = self.state()
        self.file('frontend/public/a.txt', b'current a')
        self.file('frontend/public/b.txt', b'current b')
        current = state.source_state()
        original = os.replace
        for interrupted_rollback in (False, True):
            backups = 0
            def replace(src, dst):
                nonlocal backups
                if '/old/' in str(dst):
                    backups += 1
                    if backups == 2:
                        raise KeyboardInterrupt()
                if interrupted_rollback and '/old/' in str(src):
                    raise KeyboardInterrupt()
                return original(src, dst)
            with self.subTest(rollback=interrupted_rollback), \
                    patch.object(source_snapshot.os, 'replace', side_effect=replace), self.assertRaises(KeyboardInterrupt):
                state.restore()
            self.assertEqual(state.test_evidence()['final']['status'], 'unverified')
            if interrupted_rollback:
                backup = self.out / state.restore_error['backup']
                self.assertEqual((backup / 'old/frontend/public/a.txt').read_bytes(), b'current a')
                self.assertEqual((self.out / 'frontend/public/b.txt').read_bytes(), b'current b')
            else:
                self.assertEqual(state.source_state(), current)
                self.assertEqual(list((self.out / '.arcgen/agent').glob('restore-*')), [])

    def test_rollback_restores_directory_permissions_despite_umask(self):
        path = self.file('frontend/public/guide')
        state = self.state()
        path.unlink()
        self.file('frontend/public/guide/current.txt', b'current')
        path.chmod(0o777)
        original = os.replace
        def replace(src, dst):
            if '/new/' in str(src):
                raise OSError('injected installation failure')
            return original(src, dst)
        mask = os.umask(0o022)
        try:
            with patch.object(source_snapshot.os, 'replace', side_effect=replace):
                self.assertFalse(state.restore())
        finally:
            os.umask(mask)
        self.assertTrue(state.restore_error['current_preserved'])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o777)
        self.assertEqual((path / 'current.txt').read_bytes(), b'current')

    def test_interrupt_after_successful_rename_reconciles_actual_disk_state(self):
        self.file('frontend/public/a.txt', b'old a')
        self.file('frontend/public/b.txt', b'old b')
        state = self.state()
        self.file('frontend/public/a.txt', b'current a', 0o751)
        self.file('frontend/public/b.txt', b'current b', 0o640)
        current = state.source_state()
        original = os.replace
        for phase in ('backup', 'install'):
            interrupted = False
            def replace(src, dst):
                nonlocal interrupted
                value = original(src, dst)
                if not interrupted and ('/old/' in str(dst) if phase == 'backup' else '/new/' in str(src)):
                    interrupted = True
                    raise KeyboardInterrupt()
                return value
            with self.subTest(phase=phase), patch.object(source_snapshot.os, 'replace', side_effect=replace), \
                    self.assertRaises(KeyboardInterrupt):
                state.restore()
            self.assertEqual(state.source_state(), current)
            self.assertEqual(list((self.out / '.arcgen/agent').glob('restore-*')), [])
            self.assertEqual(state.test_evidence()['final']['status'], 'unverified')
