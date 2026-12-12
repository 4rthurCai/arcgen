"""A JSX branch can map a rejected read to the same collection as a successful empty read."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arcgen import agent, config, contract, free_scaffold, hook_rules, llm
from arcgen.hooks import Context
from arcgen.requirements import Requirement, Tree


SOURCE = """import {api as load} from '../lib/api';
import {useState as state, useEffect as watch} from 'react';
function Catalog({room}) {
  const [data, put] = state(null);
  watch(() => {
    load('GET', '/records/' + room).then(r => {
      if (r.ok) put(r.data as Result);
      else put({books: [], room});
    });
  }, [room]);
  return <main>{data && (
    data.books.length === 0 ? (<p>No matches</p>) : <CatalogRows />
  )}</main>;
}
"""


@unittest.skipUnless(os.getenv('ARC_NODE_TESTS') == '1' and os.getenv('ARC_TEST_APP_MODULES'), 'uses TypeScript')
class EmptyReadTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(folder.name)
        (self.app / 'node_modules').symlink_to(Path(os.environ['ARC_TEST_APP_MODULES']).resolve())
        self.page = self.app / 'frontend/src/pages/List.tsx'
        self.page.parent.mkdir(parents=True)
        self.page.write_text(SOURCE)
        self.tree = Tree('R', {'R': Requirement('R', 'Catalog', '', None, scenarios=[
            {'id':'VIEW', 'steps':[{'When':'Open a collection.', 'Then':'Its books appear.'}]}])})
        self.spec = free_scaffold.spec(self.tree)
        self.enterContext(patch.object(config, 'WEB_PROFILE', 'full'))

    def scan(self, **kwargs):
        report = contract.check(self.app, self.spec, self.tree, **kwargs)
        self.assertIsNone(report.get('checker_error'))
        return report

    def test_independent_optional_review_matches_the_state_and_preserves_name_evidence(self):
        original = self.scan()
        report = self.scan(review_empty_read=True)
        note, = report.pop('empty_read_review')
        self.assertIn('List.tsx:8 and :12', note)
        self.assertIn('separate error UI', note)
        self.assertEqual(report, original)
        self.assertNotIn('empty_read_review', self.scan(review_empty_read=True, review_titles=True))
        with patch.object(config, 'WEB_PROFILE', 'core-feedback'):
            self.assertEqual(self.scan(review_empty_read=True), original)
        self.assertEqual(self.page.read_text(), SOURCE)
        self.page.write_text(SOURCE.replace('{books: [], room}', '[]').replace('data.books', 'data')
                             .replace("'GET', '/records/' + room", "'/records/' + room, {signal}"))
        self.assertIn('empty_read_review', self.scan(review_empty_read=True))

    def test_mismatched_writes_and_unrelated_views_are_not_failures(self):
        self.page.unlink()
        for index, (old, new) in enumerate([
                ("'GET'", "'PUT'"), ("'GET', '/records/' + room", "'/records', {...opts}"),
                ("'../lib/api'", "'../other/api'"), ('{room}', '{room, load}'),
                ('useEffect as watch', 'useMemo as watch'), ('useState as state', 'useRef as state'),
                ('r =>', '(r, put) =>'), ('r.ok', 'other.ok'), ('r.data', 'other.data'),
                ('else put', 'else store'), ('else put', 'else if (available) put'),
                ('books: []', 'books: [], ...extra'), ('books: []', 'books: [record]'),
                ('books: []', 'books: [], books: original'), ('books: []', 'other: []'),
                ('data.books', 'other.books'), ('data.books', 'data.shelves'),
                ('length === 0', 'length === 1'), ('return <main>', 'const unused = <main>'),
                ('return <main>', 'return records.map(data => <main>'),
                ('<p>No matches</p>', '"empty"'), ('return <main>', 'return <Card value={<main>')]):
            self.assertIn(old, SOURCE)
            text = SOURCE.replace(old, new)
            if 'map(data' in new:
                text = text.replace('</main>;', '</main>);')
            if 'Card value' in new:
                text = text.replace('</main>;', '</main>} />;')
            (self.page.parent / f'Sample{index}.tsx').write_text(text)
        self.assertNotIn('empty_read_review', self.scan(review_empty_read=True))

    def test_flag_is_independent_of_prior_link_reviews_and_sent_once(self):
        ctx = Context(SimpleNamespace(free=True, tree=self.tree, spec=self.spec, output=self.app, revision=1), 'repair')
        ctx.memory['feedback_review_sent'] = set(range(4))
        with patch.object(contract, 'check', wraps=contract.check) as check:
            hook_rules.names_baseline(ctx)
            self.assertFalse(check.call_args.kwargs['review_feedback'])
            self.assertTrue(check.call_args.kwargs['review_empty_read'])
            self.assertIn('non-OK GET', hook_rules.dialog_feedback(ctx).note)
            ctx.state.revision += 1
            hook_rules._names_state(ctx)
            self.assertFalse(check.call_args.kwargs['review_empty_read'])
            self.assertIsNone(hook_rules.dialog_feedback(ctx))

    def test_first_repair_receives_evidence_before_any_edits(self):
        initial = {'passed': 0, 'total': 1, 'exit': 1, 'tests': {'VIEW': {'passed': False}}}
        with patch.object(agent, '_agent_choice', side_effect=llm.ToolsUnsupported('offline')) as choose:
            agent.run(self.app, self.spec, self.tree, initial, {}, lambda: 1000)
        prompt = '\n'.join(m['content'] for m in choose.call_args.args[0])
        self.assertEqual(prompt.count('List.tsx:8 and :12'), 1)
        self.assertIn('simulated error', prompt)
        self.assertEqual(self.page.read_text(), SOURCE)
