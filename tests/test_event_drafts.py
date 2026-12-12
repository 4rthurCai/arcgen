"""Reject proven event transport errors without changing the authored UI action."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from arcgen import acceptance, acceptance_drafts, llm, request_window
from arcgen.requirements import Requirement, Tree


HEADER = "import {test,expect,withFreshSession,expectAcrossReload} from '../harness/acceptance_fixture.cjs';\n"
FIELD = "page.getByRole('button',{name:'Dock',exact:true})"
BAD = "await FIELD.dispatchEvent('paste',{clipboardData:{getData:()=> 'Parcel'}});".replace('FIELD', FIELD)


def case(sid, action):
    return (f"test('{sid} source outcome',async({{page}})=>{{\n{action}\n"
            "await expect(page.getByRole('status')).toHaveText('Saved');\n});\n")


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1', 'requires cached TypeScript and Playwright')
class EventDraftTest(unittest.TestCase):
    def setUp(self):
        modules, harness = os.getenv('ARC_TEST_APP_MODULES'), os.getenv('ARC_TEST_HARNESS')
        if not modules or not harness:
            self.skipTest('provide cached application and harness dependencies')
        folder = TemporaryDirectory(prefix='arc-event-draft-')
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        (self.out / 'node_modules').symlink_to(Path(modules).resolve())
        acceptance.setup(self.out)
        for name in ('node_modules', 'browsers'):
            (self.out / '.arcgen/harness' / name).symlink_to(Path(harness).resolve() / name)
        self.addCleanup(acceptance.SUITES.pop, str(self.out.resolve()), None)
        self.addCleanup(acceptance.REPORTS.pop, str(self.out.resolve()), None)

    def test_literal_function_paths_require_a_real_browser_receiver_and_invocation(self):
        rejected = {
            'DIRECT': BAD,
            'PAGE': "await page.dispatchEvent('#dock','click',{nested:[{listener:function(){}}]});",
            'METHOD': f"await {FIELD}.dispatchEvent('click',{{nested:{{listener(){{}}}}}});",
            'ROOT': f"await {FIELD}.dispatchEvent('click',()=>1);",
            'ALIAS': f"const held={FIELD};await held.describe('Dock').dispatchEvent('click',{{fn:()=>1}});",
            'SHARED': 'await paste(page);',
            'LOCATOR_PARAM': f'await send({FIELD});',
            'CLOSURE': 'async function sendHere(){' + BAD + '} await sendHere();',
            'STEP': "await test.step('SETUP',async()=>{" + BAD + '});',
            'FRESH': 'await withFreshSession(page,async(other)=>{' + BAD.replace('page.', 'other.') + '});',
            'RELOAD': "await expectAcrossReload(page,'retained state',async()=>{" + BAD + '});',
            'RETURNED': 'const fire=async()=> ' + BAD.removeprefix('await ').removesuffix(';') + ';await fire();',
            'LAST_METHOD': f"await {FIELD}.dispatchEvent('click',{{fn:1,fn(){{}}}});",
            'TRUE_ARM': 'true && ' + BAD,
            'NULLISH': 'null ?? ' + BAD,
            'TRUE_BRANCH': 'if(true){' + BAD + '}',
            'TRUE_CONDITIONAL': 'true ? ' + BAD.removesuffix(';') + ' : 0;',
        }
        accepted = {
            'DATA': f"await {FIELD}.dispatchEvent('click',{{detail:1,nested:[null,'()=> text',true]}});",
            'LAST_DATA': f"await {FIELD}.dispatchEvent('click',{{fn:()=>1,fn:2}});",
            'SPREAD': f"await {FIELD}.dispatchEvent('click',{{fn:()=>1,...other}});",
            'COMPUTED': f"await {FIELD}.dispatchEvent('click',{{fn:()=>1,[key]:2}});",
            'FACTORY': f"await {FIELD}.dispatchEvent('click',(()=>({{detail:1}}))());",
            'HANDLE': f"await {FIELD}.dispatchEvent('click',handle);",
            'OPAQUE_DATA': f"const data={{fn:()=>1}}; await {FIELD}.dispatchEvent('click',data);",
            'CUSTOM': "{const page={getByRole(){return this;},dispatchEvent(){}};" + BAD + '}',
            'CUSTOM_PARAM': "const custom={getByRole(){return this;},dispatchEvent(){}};await paste(custom);",
            'SPREAD_ARGS': "const custom={async dispatchEvent(event,data){return data.fn();}}; "
                           "await multi(...([custom,custom] as const),page);",
            'DESTRUCTURED_REPLACEMENT': "async function fire(){" + BAD + '} '
                                        '[fire]=[async()=>{}];await fire();',
            'UNUSED': 'async function unused(){' + BAD + '}',
            'LISTENER': "page.on('load',async()=>{" + BAD + '});',
            'UNAWAITED_RELOAD': "expectAcrossReload(page,'retained state',async()=>{" + BAD + '});',
            'CUSTOM_RELOAD': "{const expectAcrossReload=async(p,label,use)=>{}; "
                             "await expectAcrossReload(page,'custom',async()=>{" + BAD + '});}',
            'GENERATOR_RELOAD': "await expectAcrossReload(page,'state',async function*(){" + BAD + '});',
            'FALSE': 'if(false){' + BAD + '}',
            'RETURN': 'return;' + BAD,
            'BRANCH_RETURN': 'if(true)return;' + BAD,
            'AND_DEAD': 'false && ' + BAD,
            'OR_DEAD': 'true || ' + BAD,
            'TERNARY_DEAD': 'true ? 0 : ' + BAD,
            'UNKNOWN_CONDITIONAL': 'unknown ? ' + BAD.removesuffix(';') + ' : 0;',
            'GETTER': f"await {FIELD}.dispatchEvent('click',{{fn:()=>1,get value(){{return 1;}}}});",
            'CATCH': 'try{' + BAD + '}catch{}',
            'REJECTS': "await expect(" + BAD.removeprefix('await ').removesuffix(';') + ").rejects.toThrow();",
            'WRONG_SLOT': "await page.dispatchEvent('#dock',{listener:()=>1},{detail:1});",
        }
        helpers = ('async function paste(page:any){' + BAD + '}\n'
                   "async function send(field:any){await field.dispatchEvent('click',{fn:()=>1});}\n"
                   "async function multi(a:any,receiver:any,extra?:any){await receiver.dispatchEvent('click',{fn:()=>1});}\n")
        draft = HEADER + helpers + ''.join(case(sid, action) for sid, action in (rejected | accepted).items())
        parts = acceptance_drafts.split(self.out, draft)
        self.assertEqual(list(parts['eventPayloads']), list(rejected))
        self.assertEqual(parts['eventPayloads']['DIRECT'][0]['path'], 'eventInit.clipboardData.getData')
        self.assertEqual(parts['eventPayloads']['PAGE'][0]['path'], 'eventInit.nested[0].listener')
        self.assertEqual(parts['header'] + ''.join(parts['bodies'].values()), draft.strip())

    def test_reload_requires_callback_evidence_and_retains_nested_actions(self):
        header = HEADER.replace('expectAcrossReload}', 'expectAcrossReload as recheck,pasteExternalText}')
        checked = "await expect(page.getByRole('status')).toHaveText('Saved');"
        valid = {
            'INLINE': "await recheck(page,'state',async()=>{" + checked + '});',
            'RETURNED': "return recheck(page,'state',async()=>{" + checked + '});',
            'NAMED': 'const check=async()=>{' + checked + "};await recheck(page,'state',check);",
            'STABLE_LET': 'let check=async()=>{' + checked + "};await recheck(page,'state',check);",
            'ALIAS': 'const check=async()=>{' + checked + "};const observe=check;await recheck(page,'state',observe);",
            'PARAMETER': "async function run(p:any){await recheck(p,'state',async()=>{" + checked
                         + '});}await run(page);',
            'CALL_SITES': "async function run(p:any){await recheck(p,'state',async()=>{" + checked
                          + '});}await run(other);await run(page);',
            'LOCAL_LOOP': "async function run(p:any){for(const row of []){} await recheck(p,'state',async()=>{"
                          + checked + '});}await run(page);',
            'NESTED': "await recheck(page,'state',async()=>{await test.step('READBACK',async()=>{" + checked + '});});',
        }
        invalid = {
            'EMPTY': "await recheck(page,'state',async()=>{});",
            'ACTION_ONLY': "await recheck(page,'state',async()=>{await page.getByRole('button').click();});",
            'UNUSED': "const unused=async()=>{await recheck(page,'state',async()=>{" + checked + '});};',
            'DETACHED': "recheck(page,'state',async()=>{" + checked + '});',
            'CUSTOM': "const recheck=async(p,label,use)=>{};await recheck(page,'state',async()=>{" + checked + '});',
            'DEAD': "await recheck(page,'state',async()=>{if(false){" + checked + '}});',
            'OPAQUE_PAGE': "await recheck(other,'state',async()=>{" + checked + '});',
            'REASSIGNED': 'let check=async()=>{' + checked + "};check=async()=>{};await recheck(page,'state',check);",
            'MUTATED_FUNCTION': 'async function check(){' + checked
                                + "}({check}={check:async()=>{}});await recheck(page,'state',check);",
            'CYCLE': "const check=otherCheck;const otherCheck=check;await recheck(page,'state',check);",
            'GENERATOR': "await recheck(page,'state',async function*(){" + checked + '});',
            'NAMED_GENERATOR': 'async function* check(){' + checked + "}await recheck(page,'state',check);",
            'REASSIGNED_PAGE': "async function run(p:any){for(p of [other]){} await recheck(p,'state',async()=>{"
                               + checked + '});}await run(page);',
        }
        def bare(sid, body):
            return f"test('{sid} source outcome',async({{page}})=>{{{body}}});\n"
        source = header + ''.join(bare(sid, body) for sid, body in (valid | invalid).items())
        parts = acceptance_drafts.split(self.out, source)
        self.assertEqual(parts['checked'], list(valid))
        self.assertEqual(parts['steps']['NESTED'], ['READBACK'])
        action = "await recheck(page,'state',async()=>{await pasteExternalText(page,'Parcel');" + BAD + '});'
        parts = acceptance_drafts.split(self.out, header + bare('A', action))
        self.assertEqual(parts['externalPastes'], {'A':['shortcut']})
        self.assertEqual(list(parts['eventPayloads']), ['A'])
        type_only = header.replace('expectAcrossReload as recheck', 'type expectAcrossReload as recheck')
        parts = acceptance_drafts.split(self.out, type_only + bare('A', action + checked))
        self.assertEqual(parts['externalPastes'], {})
        self.assertEqual(parts['eventPayloads'], {})
        self.assertEqual(parts['checked'], ['A'])  # The real assertion outside the erased import remains.

    def test_grouped_and_tail_helpers_still_report_only_their_callers(self):
        for draft in (
                HEADER + case('BAD', 'await paste(page);') + case('GOOD', '')
                    + '\nasync function paste(page:any){' + BAD + '}\n',
                HEADER + "test.describe('Group',()=>{\n" + case('BAD', BAD) + case('GOOD', '') + '});\n'):
            with self.subTest(draft=draft):
                self.assertEqual(list(acceptance_drafts.event_payloads(self.out, draft, None)), ['BAD'])
        replaced = HEADER + case('CUSTOM', FIELD + '.dispatchEvent=async()=>{};' + BAD)
        self.assertEqual(acceptance_drafts.split(self.out, replaced)['eventPayloads'], {})

    def test_scoped_correction_keeps_valid_siblings_and_does_not_rewrite_the_action(self):
        tree = Tree('R', {'R':Requirement('R', 'Editor', '', None,
            scenarios=[{'id':sid} for sid in ('A','B','C')])})
        siblings = {sid:case(sid, '') for sid in ('A','C')}
        helper = 'async function prepare(page:any){' + "await expectAcrossReload(page,'state',async()=>{" + BAD + '});}\n'
        bad = case('B', 'await prepare(page);')
        for mode in ('repair', 'closed', 'capped'):
            calls = []
            def author(system, assignment, label, validate, **options):
                calls.append(label)
                if label.endswith('.repair'):
                    self.assertIn('will not reach the application', assignment)
                    self.assertIn('eventInit.clipboardData.getData', assignment)
                    self.assertIn('available binding pasteExternalText', assignment)
                    if mode == 'closed':
                        raise request_window.Closed()
                    return validate(case('B', "await pasteExternalText(page,'Parcel');"))
                draft = HEADER + helper + siblings['A'] + '// end-test A\n' + bad + '// end-test B\n' + siblings['C'] + '// end-test C\n'
                return options['parse_capped'](draft + "test('unfinished", True) if mode == 'capped' else validate(draft)
            with self.subTest(mode=mode), patch.object(llm, 'ask_text', side_effect=author):
                result = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
                self.assertEqual(calls, ['acceptance:R','acceptance:R.repair'])
                self.assertEqual(result['listed'], 2 if mode == 'closed' else 3, result)
                self.assertEqual(result['groups']['R']['reused'], ['A','C'])
                emitted, = acceptance.suite(self.out).values()
                self.assertIn(helper, emitted)  # Uncalled helper is retained byte-for-byte.
                for body in siblings.values():
                    self.assertIn(body, emitted)
                if mode != 'closed':
                    self.assertIn("await pasteExternalText(page,'Parcel');", emitted)
                else:
                    self.assertEqual(result['unlisted'], ['B'])

    def test_explicit_external_paste_cannot_be_replaced_by_menu_or_host_shortcut(self):
        tree = Tree('R', {'R': Requirement('R', 'Posters', 'Paste text from the system clipboard.', None,
            scenarios=[{'id':'A', 'steps':[{'When':'Inspect the poster.'}]},
                       {'id':'B', 'steps':[{'When':'Paste the caption with Ctrl+Shift+V.'}]}])})
        header = HEADER.replace('expectAcrossReload}', 'expectAcrossReload,pasteExternalText}')
        fixed = case('B', "await pasteExternalText(page,'Caption',null,'Control+Shift+v');")
        for argument, actions in [
                ('', ['shortcut']), (",page.getByRole('menuitem')", ['menu']),
                (",null,'Control+v'", ['key:Control+v']), (",null,'Meta+Shift+v'", ['key:Meta+Shift+v']),
                (",page.getByRole('menuitem'),'Meta+v'", []), (",null,'Control+k'", []),
                (",null,'Shift+Meta+v'", ['key:Shift+Meta+v'])]:
            draft = header + case('B', f"await pasteExternalText(page,'Caption'{argument});")
            self.assertEqual(acceptance_drafts.split(self.out, draft)['externalPastes'].get('B', []), actions)
        def author(system, assignment, label, validate, **options):
            self.assertIn("B: 'Control+Shift+v'", assignment)
            if label.endswith('.repair'):
                return validate(fixed)
            return validate(header + case('A', '') + '// end-test A\n'
                            + case('B', "await pasteExternalText(page,'Caption');") + '// end-test B\n')
        with patch.object(llm, 'ask_text', side_effect=author) as ask:
            report = acceptance.generate(tree, self.out, SimpleNamespace(result=lambda:{'ok':True}), workers=1)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(report['listed'], 2, report)
        self.assertEqual(report['groups']['R']['reused'], ['A'])
        text, = acceptance.suite(self.out).values()
        self.assertEqual(acceptance_drafts.split(self.out, text)['externalPastes'], {'B':['key:Control+Shift+v']})

    def test_real_transport_rejects_functions_but_accepts_data_and_browser_handles(self):
        page = '<button>Dock</button><p role="status">0</p><script>let n=0;document.querySelector("button").onclick=()=>{document.querySelector("p").textContent=String(++n)}</script>'
        data = [
            ('function', '{nested:{fn:()=>1}}', False),
            ('data', '{detail:1}', True),
            ('handle', 'await page.evaluateHandle(()=>({detail:1}))', True),
            ('wrong_value', '{detail:1}', False),
        ]
        spec = HEADER
        for sid, payload, good in data:
            spec += (f"test('{sid} transport',async({{page}})=>{{await page.setContent({json.dumps(page)});\n"
                     f"await {FIELD}.dispatchEvent('click',{payload});\n"
                     f"await expect(page.getByRole('status')).toHaveText('{1 if good or sid == 'function' else 2}');\n}});\n")
        with acceptance.on_disk(self.out, {'transport.spec.ts':spec}):
            result = acceptance._report(self.out, 'transport', [], SimpleNamespace(log_tail=lambda:''), {}, time.monotonic()+45)
        self.assertEqual((result['passed'],result['total']), (2,4), result)
        error = result['tests']['function transport']['error']
        self.assertIn('Attempting to serialize unexpected value', result['errors'][error])
        self.assertEqual(result['tests']['wrong_value transport']['failed_operation']['operation'], 'toHaveText')


if __name__ == '__main__':
    unittest.main()
