"""Role-order advice needs both an explicit source constraint and a permission decision."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arcgen import checks, hook_rules, permission_rules
from arcgen.agent_tools import Tools
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


POLICY = 'Role names do not imply an automatic cumulative permission ladder.'


def source(text=POLICY):
    return Tree('ACCESS', {'ACCESS': Requirement('ACCESS', 'Access rules', text, None)})


class PermissionSourceTest(unittest.TestCase):
    def test_only_explicit_non_cumulative_constraints(self):
        for text in (POLICY, 'These roles are not a cumulative ladder.',
                     'Role names do not grant extra operations through an implicit cumulative ladder.'):
            rules = permission_rules.constraints(source(text))
            self.assertEqual(len(rules), 1, text)
            self.assertEqual(rules[0]['requirement'], 'ACCESS')
            self.assertIn(rules[0]['text'], text)
        for text in ('Roles are cumulative.', 'Do not discard cumulative permissions.',
                     'Roles do not lose cumulative access.', 'Every operation requires a valid account.',
                     'Roles are not case-sensitive and use a cumulative permission ladder.',
                     'Role names do not grant access unless a cumulative permission ladder authorizes it.'):
            self.assertEqual(permission_rules.constraints(source(text)), [], text)

    def test_repeated_constraints_keep_one_source_location(self):
        tree = source()
        tree.nodes['OTHER'] = Requirement('OTHER', 'Other action', POLICY, 'ACCESS')
        self.assertEqual(len(permission_rules.constraints(tree)), 1)
        self.assertEqual(permission_rules.constraints(tree)[0]['requirement'], 'ACCESS')


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'uses cached TypeScript')
class PermissionReviewTest(unittest.TestCase):
    def setUp(self):
        modules = os.getenv('ARC_TEST_APP_MODULES')
        if not modules:
            self.skipTest('provide cached modules')
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        self.file = self.out / 'backend/src/routes/actions.ts'
        self.file.parent.mkdir(parents=True)

    def inspect(self, code, tree=None):
        self.file.write_text(code)
        findings = checks.route_review(self.out, tree)
        self.assertEqual(self.file.read_text(), code)
        return findings

    def test_source_bound_mutation_and_ui_permission_comparisons(self):
        variants = [
            "app.post('/records', (req,res) => { if (level(req.role) < level('Curator')) return res.status(403).json({}); save(); });",
            "app.delete('/records', (req,res) => { if (!req.user || level('Curator') > level(req.role)) return deny(res,403); remove(); });",
            "function view(role) { return {canLabel: level(role) >= level('Curator')}; }",
        ]
        for code in variants:
            with self.subTest(code=code):
                findings = self.inspect(code, source())
                self.assertEqual(len(findings), 1, findings)
                self.assertIn('Source ACCESS', findings[0])
                self.assertIn('explicit allowed and denied roles', findings[0])
                self.assertIn('not proof of a defect', findings[0])
                self.assertIn('Curator', findings[0])
        # Changing role names and function names retains the same structural evidence.
        changed = variants[0].replace('Curator', 'Approver').replace('level', 'position')
        self.assertEqual(len(self.inspect(changed, source())), 1)

    def test_absent_or_cumulative_policy_does_not_activate_review(self):
        code = "function view(role) { return {canEdit: level(role) >= level('Writer')}; }"
        for tree in (None, source('Roles are cumulative.'), source('Editing requires permission.')):
            self.assertEqual(self.inspect(code, tree), [])

    def test_repeated_threshold_does_not_hide_a_different_permission(self):
        code = '\n'.join("function view%s(role) { return {canEdit: level(role) >= level('%s')}; }" % (i, role)
                         for i, role in enumerate(['Writer'] * 6 + ['Moderator']))
        findings = self.inspect(code, source())
        self.assertEqual(len(findings), 1)
        self.assertIn("level('Writer')", findings[0])
        self.assertIn("level('Moderator')", findings[0])
        self.assertEqual(findings[0].count("level('Writer')"), 1)

    def test_edit_hook_reports_source_evidence_once_without_blocking(self):
        code = "app.post('/records', (req,res) => { if (level(req.role) < level('Curator')) return res.status(403).json({}); });"
        self.file.write_text(code)
        state = Tools(self.out, {'free': True}, source(), {}, lambda: 10000)
        context = Context(state, 'build')
        args = {'path': str(self.file.relative_to(self.out))}
        effect = hook_rules.edited_routes(context, 'write_file', args, '1 lines written')
        self.assertIn('Source ACCESS', effect.note)
        self.assertFalse(effect.block)
        self.assertIsNone(hook_rules.edited_routes(context, 'write_file', args, '1 lines written'))
        self.assertEqual(self.file.read_text(), code)

    def test_unrelated_comparisons_explicit_sets_and_non_denials_are_not_flagged(self):
        variants = [
            "const canShow = score > 4;",
            "const rows = roles.sort((a,b) => level(a.role) - level(b.role));",
            "const value = level(role) > level('Curator');",
            "function view(role) { return {canLabel: ['Curator','Approver'].includes(role)}; }",
            "function view(role) { return {canLabel: level(role) >= score('Curator')}; }",
            "app.post('/records', (req,res) => { if (level(req.role) < level('Curator')) return res.status(400).json({}); });",
            "app.get('/records', (req,res) => { if (level(req.role) < level('Curator')) return res.status(403).json({}); });",
            "app.post('/records', (req,res) => { if (level(req.role) < level('Curator')) log(403); });",
            "app.post('/records', (req,res) => { if (level(req.role) < level('Curator')) return res.json({invoice: lookup(403)}); });",
            "function view(role) { return {canExport: auditMetric(level(role) >= level('Curator'))}; }",
            "app.post('/records', (req,res) => { if (auditMetric(level(req.role) < level('Curator'))) return res.status(403).json({}); });",
            "// function view(role) { return {canLabel: level(role) > level('Curator')}; }",
            'const text = "canLabel: level(role) > level(\'Curator\')";',
        ]
        for code in variants:
            with self.subTest(code=code):
                self.assertEqual(self.inspect(code, source()), [])


if __name__ == '__main__':
    unittest.main()
