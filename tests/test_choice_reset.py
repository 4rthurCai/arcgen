"""A response default can overwrite an explicit selection equal to the initial value."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, config, contract, free_scaffold, hook_rules, llm
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


SOURCE = """import {useEffect as watch, useState as pair} from 'react';
import {api as load} from '../lib/api';
import {ChoiceField as Picker} from '../lib/choice';
function Shipment({region}) {
  const [service, choose] = pair('Local');
  watch(() => {
    load('GET', '/quote/' + region + '/' + service).then(reply => {
      if (!reply.ok) return;
      const rates = reply.data?.services ?? [];
      if (rates.length) {
        choose(old => (old === 'Local' ? reply.data?.preferred ?? 'Local' : old));
      }
    });
  }, [region, service]);
  return <Picker aria-label="Service" options={options} value={service}
    onValueChange={v => { choose(v); clearQuote(); }} />;
}
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_APP_MODULES'), 'uses TypeScript')
class ChoiceResetTest(unittest.TestCase):
    def setUp(self):
        self.app = Path(self.enterContext(TemporaryDirectory()))
        (self.app / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
        self.page = self.app / 'frontend/src/pages/Form.tsx'
        self.page.parent.mkdir(parents=True)
        self.page.write_text(SOURCE)
        self.tree = Tree('R', {'R': Requirement('R', 'Delivery', '', None, scenarios=[
            {'id': 'QUOTE', 'steps': [{'When': 'Choose a service.', 'Then': 'Show the price.'}]}])})
        self.spec = free_scaffold.spec(self.tree)
        self.enterContext(patch.object(config, 'WEB_PROFILE', 'full'))

    def scan(self, **kwargs):
        report = contract.check(self.app, self.spec, self.tree, **kwargs)
        self.assertIsNone(report.get('checker_error'))
        return report

    def test_popup_and_native_match_their_own_change_handler_only(self):
        native = SOURCE.replace('<Picker ', '<select ').replace('options={options} ', '').replace(
            'onValueChange={v => { choose(v); clearQuote(); }} />',
            'onChange={e => choose(e.currentTarget.value)}><option value="Local">Bike</option></select>')
        for view in [SOURCE, SOURCE.replace('v => { choose(v); clearQuote(); }', 'choose'), native,
                     SOURCE.replace('<Picker ', '<Picker disabled={false} '),
                     SOURCE.replace('watch(() => {', 'watch(() => { let cancelled = false;')
                     .replace('!reply.ok', 'cancelled || !reply.ok').replace('<Picker ', '<Picker disabled={loading} ')]:
            self.page.write_text(view)
            original = self.scan()
            report = self.scan(review_choice=True)
            note, = report.pop('choice_review')
            self.assertIn('Form.tsx:11 and :15', note)
            self.assertIn('submitted value and response before changing server rules', note)
            self.assertIn('saved choice after reload', note)
            self.assertEqual(original, report)
            self.assertEqual(view, self.page.read_text())
        self.page.write_text(native.replace('<option ', '<option disabled '))
        self.assertNotIn('choice_review', self.scan(review_choice=True))

    def test_no_hint_for_uncertain_or_guarded_bindings(self):
        self.page.unlink()
        for index, (old, new) in enumerate([
            ("'GET'", "'POST'"), ("'../lib/api'", "'../other/api'"), ("'../lib/choice'", "'../other/choice'"),
            ('useState as pair', 'useMemo as pair'), ('useEffect as watch', 'useCallback as watch'),
            ('{region}', '{region, Picker}'), ('reply =>', '(reply, choose) =>'),
            ('[region, service]', '[region]'), ('reply.data?.preferred', 'other.data?.preferred'),
            ('old ===', 'service ==='), ("=== 'Local'", "=== 'Other'"), ("'Local'", "''"),
            (' : old)', ' : service)'), ('choose(old', 'if (!touched) choose(old'),
            ('choose(old', 'if (touched.current) return; choose(old'),
            ("load('GET'", "if (touched.current) return; load('GET'"),
            ("load('GET'", "if (!touched.current) load('GET'"),
            ('!reply.ok', 'touched.current || !reply.ok'),
            ('options={options}', "options={['Bike', 'Van']}"),
            ('options={options}', "options={[{value:'Local', label:'Bike', disabled:true}]}"),
            ('rates.length', 'rates.length && !touched'), ('choose(old', 'chooseOther(old'),
            ('value={service}', 'value={other}'), ('choose(v)', 'choose(other)'),
            ('choose(v)', 'chooseOther(v)'), ('onValueChange', 'onChange'),
            ('<Picker ', '<Picker {...fields} '), ('<Picker ', '<Picker disabled '),
            ('<Picker ', '<select '), ('<Picker ', '<Unrelated '), (' />;', ' >;'),
        ]):
            self.assertIn(old, SOURCE)
            (self.page.parent / f'Control{index}.tsx').write_text(SOURCE.replace(old, new))
        self.assertNotIn('choice_review', self.scan(review_choice=True))

    def test_advisory_budget_is_independent_and_no_stop_review(self):
        self.assertNotIn('choice_review', self.scan(review_choice=True, review_titles=True))
        with patch.object(config, 'WEB_PROFILE', 'core-feedback'):
            self.assertEqual(self.scan(review_choice=True), self.scan())
        ctx = Context(SimpleNamespace(free=True, tree=self.tree, spec=self.spec, output=self.app, revision=1), 'build')
        ctx.memory['feedback_review_sent'] = set(range(4))
        self.page.write_text(SOURCE.replace("=== 'Local'", "=== 'Other'"))
        hook_rules.names_baseline(ctx)
        self.assertIsNone(hook_rules.dialog_feedback(ctx))
        self.page.write_text(SOURCE)
        ctx.state.revision += 1
        hook_rules._names_state(ctx)
        self.assertIn('different server default', hook_rules.dialog_feedback(ctx).note)
        with patch.object(contract, 'check', wraps=contract.check) as check:
            ctx.state.revision += 1
            hook_rules._names_state(ctx)
            self.assertFalse(check.call_args.kwargs['review_choice'])
            self.assertIsNone(hook_rules.dialog_feedback(ctx))

    def test_first_repair_request_has_the_unedited_source_finding_once(self):
        initial = {'passed': 0, 'total': 1, 'exit': 1, 'tests': {'QUOTE': {'passed': False}}}
        with patch.object(agent, '_agent_choice', side_effect=llm.ToolsUnsupported('offline')) as choose:
            agent.run(self.app, self.spec, self.tree, initial, {}, lambda: 1000)
        prompt = '\n'.join(m['content'] for m in choose.call_args.args[0])
        self.assertEqual(prompt.count('Form.tsx:11 and :15'), 1)
        self.assertIn('pending change', prompt)
        self.assertEqual(self.page.read_text(), SOURCE)
