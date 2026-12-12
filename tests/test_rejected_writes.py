"""A rejected complete write can be corrected without changing the live file first."""

import copy
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, checks, free_scaffold, hook_rules, lint, llm, rejected_write, shell
from arcgen.agent_tools import Tools, schema
from arcgen.requirements import Requirement, Tree


PATH = 'frontend/src/pages/Workspace.ts'
OLD = 'export const saved = "Existing workspace";\r\n'
FORBIDDEN = "window.dispatchEvent(new Event('change'));"
DRAFT = ('export const title = "Draft workspace";\n'
         + '\n'.join(f'// independent section {n}' for n in range(250))
         + '\nexport function change() { ' + FORBIDDEN + ' }\n')


class RejectedWriteTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='arc-rejected-write-')
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.live = self.out / PATH
        self.live.parent.mkdir(parents=True)
        self.live.write_bytes(OLD.encode())
        self.tree = Tree('R', {'R': Requirement('R', 'Workspace', '', None,
            scenarios=[{'id': 'R-EDIT', 'steps': []}])})
        self.spec = free_scaffold.spec(self.tree)
        self.state = self.tools()

    def tools(self):
        initial = {'exit': 1, 'passed': 0, 'total': 1, 'tests': {'R workspace': {'passed': False}}}
        return Tools(self.out, self.spec, self.tree, initial, lambda: 1000)

    def rejected(self, path=PATH, content=DRAFT):
        with self.assertRaisesRegex(ValueError, 'forbidden') as raised:
            self.state.write_file(path, content)
        message = str(raised.exception)
        found = re.search(r'draft="([0-9a-f]+)"', message)
        self.assertIsNotNone(found, message)
        self.assertNotIn('independent section', message)
        return found[1]

    def test_small_patch_retains_entire_rejected_write_without_touching_live_state(self):
        before = self.state.snapshot()
        token = self.rejected()
        self.assertEqual(self.state.snapshot(), before)
        self.assertEqual(self.state.revision, 0)
        self.assertFalse(self.state.dirty)
        self.assertEqual(self.live.read_bytes(), OLD.encode())
        self.assertNotIn('Draft workspace', self.state.read_file(PATH))
        self.assertEqual(self.state.search('independent section'), '')
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;')  # Ordinary edit reads only live bytes.
        note = self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertIn('lines written', note)
        self.assertEqual(self.live.read_text(), DRAFT.replace(FORBIDDEN, 'return 1;'))
        self.assertEqual(self.state.revision, 1)
        self.assertTrue(self.state.dirty)
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, 'return 1;', 'return 2;', draft=token)

    def test_bad_token_path_and_ambiguous_anchors_leave_live_bytes_and_draft_intact(self):
        token = self.rejected()
        for path, old, draft in ((PATH, FORBIDDEN, 'not-the-token'),
                ('frontend/src/pages/Other.ts', FORBIDDEN, token),
                (PATH, '// independent section', token), (PATH, '', token), (PATH, 'missing anchor', token)):
            with self.subTest(path=path, old=old, draft=draft), self.assertRaises(ValueError):
                self.state.edit_file(path, old, 'return 1;', draft=draft)
            self.assertEqual(self.live.read_bytes(), OLD.encode())
            self.assertEqual(self.state.revision, 0)
        self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertIn('return 1;', self.live.read_text())

    def test_remaining_forbidden_call_is_rejected_and_new_token_can_fix_it(self):
        token = self.rejected(content=DRAFT + "\nwindow.dispatchEvent(new Event('other'));\n")
        with self.assertRaisesRegex(ValueError, 'forbidden') as error:
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        replacement = re.search(r'draft="([0-9a-f]+)"', str(error.exception))[1]
        self.assertNotEqual(replacement, token)
        self.assertEqual(self.live.read_bytes(), OLD.encode())
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, 'return 1;', 'return 2;', draft=token)
        self.state.edit_file(PATH, "window.dispatchEvent(new Event('other'));", '', draft=replacement)
        self.assertIn('return 1;', self.live.read_text())
        self.assertEqual(self.state.revision, 1)

    def test_missing_empty_and_changed_published_bytes_are_distinct_bases(self):
        for original, changed in ((None, b''), (b'', None), (OLD.encode(), OLD.replace('\r\n', '\n').encode())):
            with self.subTest(original=original, changed=changed):
                if self.live.exists():
                    self.live.unlink()
                if original is not None:
                    self.live.write_bytes(original)
                token = self.rejected()
                if changed is None:
                    self.live.unlink()
                else:
                    self.live.write_bytes(changed)
                with self.assertRaisesRegex(ValueError, 'changed'):
                    self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
                self.assertEqual(self.live.read_bytes() if self.live.exists() else None, changed)
                # Restoring the old bytes cannot resurrect a rejected stale token.
                if self.live.exists():
                    self.live.unlink()
                if original is not None:
                    self.live.write_bytes(original)
                with self.assertRaises(ValueError):
                    self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)

    def test_absent_file_can_be_created_by_its_own_draft(self):
        self.live.unlink()
        token = self.rejected()
        self.assertFalse(self.live.exists())
        self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertEqual(self.live.read_text(), DRAFT.replace(FORBIDDEN, 'return 1;'))

    def test_intervening_publication_shell_restore_finish_and_new_session_invalidate(self):
        for action in ('write', 'shell', 'restore', 'finish', 'session'):
            with self.subTest(action=action):
                self.state = self.tools()
                token = self.rejected()
                if action == 'write':
                    self.state.write_file('frontend/src/pages/Peer.ts', 'export {};')
                elif action == 'shell':
                    with patch.object(shell, 'run', return_value='exit 0\n'):
                        self.state.shell('true')
                elif action == 'restore':
                    # Unchanged checkpoints skip restoration. Change a sibling
                    # on disk without first invalidating the draft via a tool.
                    peer = self.live.with_name('Peer.ts')
                    previous = peer.read_bytes() if peer.exists() else None
                    peer.write_text('export const changed = true;')
                    self.assertTrue(self.state.restore())
                    self.assertEqual(peer.read_bytes() if peer.exists() else None, previous)
                elif action == 'finish':
                    self.state.finish('done')
                else:
                    self.state = self.tools()
                with self.assertRaises(ValueError):
                    self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)

    def test_ownership_and_size_limits_never_create_drafts_from_forbidden_paths(self):
        for path in ('frontend/src/lib/api.ts', '.arcgen/e2e/hidden.spec.ts', '../escape.ts'):
            with self.subTest(path=path), self.assertRaises(ValueError) as error:
                self.state.write_file(path, DRAFT)
            self.assertNotRegex(str(error.exception), r'draft="')
        token = self.rejected()
        with self.assertRaisesRegex(ValueError, 'forbidden') as error:
            self.state.write_file(PATH, DRAFT + ('// bounded memory \u4e00\n' * 10_000))
        self.assertNotRegex(str(error.exception), r'draft="')
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        token = self.rejected()
        self.live.unlink()
        peer = self.out / 'frontend/src/lib/api.ts'
        peer.parent.mkdir(parents=True)
        peer.write_text('export {};')
        self.live.symlink_to(peer)
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertEqual(peer.read_text(), 'export {};')
        self.live.unlink()
        self.live.write_bytes(OLD.encode())
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)

    def test_changed_ownership_invalidates_the_token_even_when_later_restored(self):
        token = self.rejected()
        self.state.compiler.add(PATH)
        with self.assertRaisesRegex(ValueError, 'Read-only'):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.state.compiler.remove(PATH)
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertEqual(self.live.read_bytes(), OLD.encode())

    def test_non_regular_targets_cannot_block_or_obscure_the_interop_diagnosis(self):
        for kind in ('directory', 'fifo'):
            with self.subTest(kind=kind):
                target = self.out / ('frontend/src/' + kind + '.ts')
                if kind == 'directory':
                    target.mkdir()
                else:
                    os.mkfifo(target)
                with self.assertRaisesRegex(ValueError, 'forbidden') as error:
                    self.state.write_file(str(target.relative_to(self.out)), DRAFT)
                self.assertNotRegex(str(error.exception), r'draft="')
        token = self.rejected()
        self.live.unlink()
        os.mkfifo(self.live)
        with self.assertRaisesRegex(OSError, 'regular file'):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.live.unlink()
        self.live.write_bytes(OLD.encode())
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)

    def test_base_descriptor_closes_on_invalid_type_and_failed_read(self):
        folder = self.out / 'folder'
        folder.mkdir()
        for target in (folder, self.live):
            with self.subTest(target=target), \
                    patch.object(rejected_write.os, 'close', wraps=os.close) as closed, \
                    patch.object(rejected_write.os, 'read', side_effect=OSError('read unavailable')):
                with self.assertRaises(OSError):
                    rejected_write.fingerprint(target)
                closed.assert_called_once()
                with self.assertRaises(OSError):
                    os.fstat(closed.call_args.args[0])

    def test_only_the_latest_rejected_path_is_retained(self):
        original = self.rejected()
        peer = 'frontend/src/pages/Peer.ts'
        latest = self.rejected(peer)
        with self.assertRaises(ValueError):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=original)
        self.state.edit_file(peer, FORBIDDEN, 'return 1;', draft=latest)
        self.assertEqual((self.out / peer).read_text(), DRAFT.replace(FORBIDDEN, 'return 1;'))
        self.assertEqual(self.live.read_bytes(), OLD.encode())

    def test_dispatch_and_checkpoint_expose_only_explicit_token_and_unpublished_status(self):
        declared = next(t['function'] for t in schema(self.spec) if t['function']['name'] == 'edit_file')
        self.assertEqual(declared['parameters']['properties']['draft']['type'], 'string')
        token = self.rejected()
        checkpoint = json.loads(self.state.context_snapshot())
        self.assertEqual(checkpoint['rejected_write'], {'path': PATH, 'draft': token, 'published': False})
        self.assertNotIn('independent section', json.dumps(checkpoint))
        with patch.object(self.state, 'write_file', wraps=self.state.write_file) as write:
            error = self.state.dispatch('write_file', {'path': PATH})
            self.assertIn('Missing required fields', error)
            write.assert_not_called()
        result = self.state.dispatch('edit_file', {'path': PATH, 'old': FORBIDDEN, 'new': 'return 1;', 'draft': token})
        self.assertIn('lines written', result)
        self.assertNotIn('rejected_write', json.loads(self.state.context_snapshot()))

    def test_base_is_rechecked_after_normalization_before_publishing(self):
        token = self.rejected()
        normalize = self.state._normalise
        def intervening(path, content):
            value = normalize(path, content)
            self.live.write_text('export const external = true;')
            return value
        with patch.object(self.state, '_normalise', side_effect=intervening), self.assertRaisesRegex(ValueError, 'changed'):
            self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertEqual(self.live.read_text(), 'export const external = true;')

    def test_build_loop_can_correct_a_complete_rejected_write_in_one_small_next_turn(self):
        def turn(name, **args):
            value = {'role': 'assistant', 'tool_calls': [{'id': 'call', 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args)}}]}
            return SimpleNamespace(message=SimpleNamespace(model_dump=lambda **kw: copy.deepcopy(value)))
        requests = []
        def reply(messages, *args, **kwargs):
            requests.append(copy.deepcopy(messages))
            if len(requests) == 1:
                return turn('write_file', path=PATH, content=DRAFT)
            if len(requests) == 2:
                self.assertEqual(self.live.read_bytes(), OLD.encode())
                feedback = next(m['content'] for m in reversed(messages) if m['role'] == 'tool')
                error = json.loads(feedback)['error']
                token = re.search(r'draft="([0-9a-f]+)"', error)[1]
                return turn('edit_file', path=PATH, old=FORBIDDEN, new='return 1;', draft=token)
            return turn('finish', summary='done')
        with patch.object(llm, '_complete', side_effect=reply), \
                patch.object(hook_rules, 'default_hooks', return_value=[]):
            session = agent.build(self.out, self.spec, self.tree, {}, lambda: 3000)
        self.assertEqual(session['reason'], 'finished')
        self.assertEqual(len(requests), 3)
        self.assertEqual(session['tool_calls'], {'write_file': 1, 'edit_file': 1, 'finish': 1})
        self.assertEqual(self.live.read_text(), DRAFT.replace(FORBIDDEN, 'return 1;'))

    @unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript and esbuild')
    def test_corrected_draft_uses_real_normalization_and_write_time_parse_feedback(self):
        (self.out / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
        token = self.rejected()
        self.state.edit_file(PATH, FORBIDDEN, 'return 1;', draft=token)
        self.assertEqual(checks.syntax(self.out, PATH), '')
        # Parse errors have always been published with immediate feedback, not an interop gate.
        token = self.rejected()
        note = self.state.edit_file(PATH, FORBIDDEN, 'const = ;', draft=token)
        self.assertIn('does not parse', note)
        self.assertIn('const = ;', self.live.read_text())
        self.assertTrue(checks.syntax(self.out, PATH))
        self.assertFalse(lint.interop_problems(self.live.read_text(), PATH, self.out))


if __name__ == '__main__':
    unittest.main()
