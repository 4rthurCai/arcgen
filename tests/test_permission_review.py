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
LOCAL = 'Signing out terminates only the current web session.'


def source(text=POLICY):
    return Tree('ACCESS', {'ACCESS': Requirement('ACCESS', 'Access rules', text, None)})


class PermissionSourceTest(unittest.TestCase):
    def test_logout_scope_requires_explicit_source_text(self):
        for text in [LOCAL, 'The dialog explains that sign-out affects only the current browser session.',
                     'Logout ends only the current session.']:
            record = permission_rules.local_sign_out(source(text))
            self.assertEqual(record['requirement'], 'ACCESS')
            self.assertIn(record['text'], text)
        for text in ['Sign out', 'Logout ends all sessions.', 'Example: ' + LOCAL,
                     'If enabled, ' + LOCAL, LOCAL[:-1] + '?',
                     'File contents in JSON string notation are "' + LOCAL + '"']:
            self.assertIsNone(permission_rules.local_sign_out(source(text)), text)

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

    def test_logout_review_preserves_session_and_password_reset_boundaries(self):
        def handler(sql, path='sign-out'):
            return ("app.post('/auth/" + path + "', (req,res) => {db.prepare('" + sql + "').run(req.user);});")
        for sql in ['UPDATE sessions SET active = 0 WHERE account_id = ?',
                    'DELETE FROM web_sessions WHERE userId=?', 'UPDATE session SET revoked = true']:
            code = handler(sql)
            notes = self.inspect(code, source(LOCAL))
            self.assertEqual(len(notes), 1, notes)
            self.assertIn('a second session', notes[0])
            self.assertIn('Source ACCESS', notes[0])
            self.assertEqual(self.inspect(code, source()), [])
        for code in [handler('DELETE FROM sessions WHERE id = ?'),
                     handler('UPDATE sessions SET active=0 WHERE account_id=? AND token=?'),
                     handler('DELETE FROM sessions WHERE user_id=?', 'reset'),
                     handler('DELETE FROM sessions', 'logout-all'),
                     handler('UPDATE devices SET active=0'), '// ' + handler('DELETE FROM sessions')]:
            self.assertEqual(self.inspect(code, source(LOCAL)), [], code)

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

    def test_same_numeric_table_and_stable_local_lookup_supply_advisory(self):
        table = "const WEIGHTS = {Reader: 1, Curator: 2, Pilot: 3};\n"
        variants = [
            "function view(role) { return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator}; }",
            "function view(role) { const n = WEIGHTS[role] ?? 0; return {canInspect: n >= WEIGHTS['Curator']}; }",
            "function view(role) { const n = role ? WEIGHTS[role] ?? 0 : 0; return {canInspect: n >= WEIGHTS.Curator}; }",
            "app.patch('/records', (req,res) => { const n = WEIGHTS[req.role] ?? 0; if (WEIGHTS.Curator > n) return res.status(403).json({}); save(); });",
        ]
        for code in variants:
            with self.subTest(code=code):
                findings = self.inspect(table + code, source())
                self.assertEqual(len(findings), 1, findings)
                self.assertIn('Source ACCESS', findings[0])
                self.assertIn('Curator', findings[0])
                self.assertIn('not proof of a defect', findings[0])
                self.assertNotIn('use sites are unverified', findings[0])
        self.assertEqual(self.inspect(table + variants[0], source('Roles are cumulative.')), [])

    def test_returned_plain_flags_are_reported_as_unverified_uses(self):
        code = ("export const WEIGHTS: Record<string, number> = {Reader:1, Curator:2, Pilot:3};\n"
            "export function flags(role: string | null) { const n = role ? WEIGHTS[role] ?? 0 : 0; "
            "return {inspect: n >= WEIGHTS.Curator, fly: n >= WEIGHTS.Pilot}; }")
        findings = self.inspect(code, source())
        self.assertEqual(len(findings), 1, findings)
        self.assertIn('returned role-threshold flags', findings[0])
        self.assertIn('use sites are unverified', findings[0])
        self.assertIn('n >= WEIGHTS.Curator', findings[0])
        self.assertIn('n >= WEIGHTS.Pilot', findings[0])
        self.assertNotIn('uses ordered role comparisons for permission decisions', findings[0])

    def test_numeric_order_review_requires_same_literal_binding_and_a_relevant_use(self):
        table = "const WEIGHTS = {Reader:1, Curator:2, Pilot:3};\n"
        values = [
            "const OTHER = {Reader:1, Curator:2}; function view(role) {return {canInspect: WEIGHTS[role] >= OTHER.Curator};}",
            "function view(WEIGHTS, role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}",
            "function view(role) { let n = WEIGHTS[role]; return {canInspect: n >= WEIGHTS.Curator};}",
            "function view(role) { const n = WEIGHTS[role]; function nested(n) {return {canInspect: n >= WEIGHTS.Curator};} }",
            "function view(role) { const n = WEIGHTS[role]; return function() {return {canInspect: n >= WEIGHTS.Curator};}; }",
            "WEIGHTS.Curator = 7; function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}",
            "const alias = WEIGHTS; alias.Curator = 7; function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}",
            "const config = {WEIGHTS}; config.WEIGHTS.Curator = 7; function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}",
            "(WEIGHTS.Curator satisfies number) = 7; function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}",
            "change(WEIGHTS); function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}",
            "function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Unknown};}",
            "const order = roles.sort((a,b) => WEIGHTS[a.role] - WEIGHTS[b.role]);",
            "function view(role) {return {canInspect: ['Curator','Pilot'].includes(role)};}",
            "const metric = WEIGHTS[role] >= WEIGHTS.Curator;",
            "function view(role) {return {text: String(WEIGHTS[role] >= WEIGHTS.Curator)};}",
            "app.post('/records',(req,res) => {if (WEIGHTS[req.role] < WEIGHTS.Curator) return res.status(400).json({});});",
            "function view(role) {const n = flag ? WEIGHTS[role] : 0; return {canInspect: n >= WEIGHTS.Curator};}",
        ]
        for code in values:
            with self.subTest(code=code):
                self.assertEqual(self.inspect(table + code, source()), [])
        for other in ("let WEIGHTS = {Reader:1, Curator:2};", "const WEIGHTS = load();",
                      "const WEIGHTS = {Reader:1, Curator:'two'};", "const WEIGHTS = {...base, Curator:2};",
                      "const WEIGHTS = {Reader:1, __proto__:2};", 'const WEIGHTS = {Reader:1, "__proto__":2};'):
            self.assertEqual(self.inspect(other + "function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}", source()), [])

    def test_real_permission_use_wins_dedup_over_an_earlier_returned_flag(self):
        code = ("const WEIGHTS = {Reader:1, Curator:2};\n"
            "function first(role) {return {inspect: WEIGHTS[role] >= WEIGHTS.Curator};}\n"
            "app.patch('/records', (req,res) => {if (WEIGHTS[req.role] < WEIGHTS.Curator) return res.status(403).json({});});")
        findings = self.inspect(code, source())
        self.assertEqual(len(findings), 1, findings)
        self.assertIn('line 3: WEIGHTS[req.role] < WEIGHTS.Curator', findings[0])
        self.assertNotIn('use sites are unverified', findings[0])
        self.assertNotIn('WEIGHTS[role] >= WEIGHTS.Curator', findings[0])

    def test_proto_literal_is_not_a_numeric_own_member(self):
        for key in ('__proto__', '"__proto__"'):
            code = (f'const WEIGHTS = {{Reader:1, {key}:2}}; '
                'function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.__proto__};}')
            self.assertEqual(self.inspect(code, source()), [])

    def test_top_level_nonpermission_conditions_do_not_abort_other_file_findings(self):
        control = "if (low < high) { log('display range'); }\nif (level(role) < level('Curator')) {}"
        (self.file.parent / 'range.ts').write_text(control)
        findings = self.inspect("const WEIGHTS={Reader:1,Curator:2}; function view(role) {return {canInspect: WEIGHTS[role] >= WEIGHTS.Curator};}", source())
        self.assertEqual(len(findings), 1, findings)
        self.assertIn('actions.ts:', findings[0])
        self.assertEqual((self.file.parent / 'range.ts').read_text(), control)

    def test_repeated_threshold_does_not_hide_a_different_permission(self):
        code = '\n'.join("function view%s(role) { return {canEdit: level(role) >= level('%s')}; }" % (i, role)
                         for i, role in enumerate(['Writer'] * 6 + ['Moderator']))
        findings = self.inspect(code, source())
        self.assertEqual(len(findings), 1)
        self.assertIn("level('Writer')", findings[0])
        self.assertIn("level('Moderator')", findings[0])
        self.assertEqual(findings[0].count("level('Writer')"), 1)

    def test_edit_hook_reports_source_evidence_once_without_blocking(self):
        variants = ["app.post('/records', (req,res) => { if (level(req.role) < level('Curator')) return res.status(403).json({}); });",
            "const WEIGHTS = {Reader:1,Curator:2}; function view(role) {return {inspect: WEIGHTS[role] >= WEIGHTS.Curator};}"]
        for code in variants:
            with self.subTest(code=code):
                self.file.write_text(code)
                state = Tools(self.out, {'free': True}, source(), {}, lambda: 10000)
                context = Context(state, 'build')
                args = {'path': str(self.file.relative_to(self.out))}
                effect = hook_rules.edited_routes(context, 'write_file', args, '1 lines written')
                self.assertIn('Source ACCESS', effect.note)
                self.assertFalse(effect.block)
                self.assertIsNone(hook_rules.edited_routes(context, 'write_file', args, '1 lines written'))
                self.assertEqual(self.file.read_text(), code)

    def test_line_shifts_do_not_repeat_edit_advice_but_real_changes_still_do(self):
        state = Tools(self.out, {'free': True}, source(), {}, lambda: 10000)
        context = Context(state, 'repair')
        args = {'path': str(self.file.relative_to(self.out))}

        def edit(code):
            self.file.write_text(code)
            return hook_rules.edited_routes(context, 'edit_file', args, '8 lines written')

        code = "api.post('/collections', (req,res) => { if (level(req.role) < level('Editor')) return res.status(403).json({}); });"
        self.assertIn('line 1', edit(code).note)
        self.assertIsNone(edit('// unrelated\n\n' + code))
        self.assertIn('line 3', checks.route_review(self.out, state.tree)[0])
        self.assertIn('Source ACCESS', edit(code.replace('/collections', '/members')).note)
        self.assertIn('Moderator', edit(code.replace('Editor', 'Moderator')).note)
        table = "const LEVEL={Viewer:1, Editor:2};\nfunction flags(role) {return {canEdit: LEVEL[role] >= LEVEL.Editor};}"
        self.assertIn('line 2', edit(table).note)
        self.assertIsNone(edit('\n' + table))
        self.assertIn('line 3', edit('\n' + table.replace('Editor:2', 'Editor:4')).note)
        self.assertIn('line 2', edit(table.replace('canEdit', 'canInvite')).note)
        guarded = table.replace('canEdit: ', 'canEdit: owner && ')
        self.assertIsNotNone(edit(guarded))
        self.assertIsNotNone(edit(guarded.replace('&&', '||')))
        alias = ("const LEVEL={Viewer:1, Editor:2}; function flags(user,other) {"
                 "const n=LEVEL[user.role] ?? 0; return {canEdit: n >= LEVEL.Editor};}")
        self.assertIsNotNone(edit(alias))
        self.assertIsNone(edit('\n' + alias))
        self.assertIsNotNone(edit(alias.replace('user.role', 'other.role')))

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
