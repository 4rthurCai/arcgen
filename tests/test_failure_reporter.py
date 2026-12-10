"""Completed field edits reach repair evidence without their input values."""

from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Node is required for reporter controls')
class FailureReporterTest(unittest.TestCase):
    def test_recent_fill_is_bounded_and_never_copies_values_or_failed_actions(self):
        script = r'''
const assert = require('node:assert/strict');
const Reporter = require(process.argv[1]);
function step(title, locator, start, extra = {}) {
  return {title, category:'pw:api', params:{locator, value:'PRIVATE_VALUE'},
    startTime:new Date(start), duration:1, steps:[], ...extra};
}
const terminal = 'Expected saved heading';
const failure = step('expect.toBeVisible', 'heading Saved', 20,
  {category:'expect', error:{message:terminal}});
function report(steps) {
  const result = {status:'failed', errors:[{message:terminal}], steps, attachments:[]};
  new Reporter().onTestEnd({}, result);
  return JSON.parse(result.attachments[0].body.toString());
}
const open = step('Click Open', 'button Open', 1);
const fill = step('Fill "PRIVATE_VALUE"', 'textbox Title', 4);
const save = step('Click Save', 'button Save', 8);
const expected = [{operation:'Fill', target:'textbox Title'}, {operation:'Click', target:'button Save'}];
assert.deepEqual(report([open, fill, save, failure]).previous_actions, expected);
assert(!JSON.stringify(report([open, fill, save, failure])).includes('PRIVATE_VALUE'));
for (const extra of [
  {error:{message:'earlier caught failure'}}, {duration:-1}, {duration:30},
  {category:'expect'},
  {category:'fixture', steps:[step('Fill "PRIVATE_VALUE"', 'textbox FixtureOnly', 12)]},
]) {
  const wrong = step('Fill "PRIVATE_VALUE"', 'textbox Unfinished', 10, extra);
  assert.deepEqual(report([open, fill, save, wrong, failure]).previous_actions, expected);
}
const nested = {category:'test.step', title:'SAVE When save the draft', steps:[open, fill, save, failure]};
assert.deepEqual(report([nested]).previous_actions, expected);
assert.equal(report([nested]).failed_operation.group, nested.title);
const longField = step('Fill "PRIVATE_VALUE"', 'textbox ' + 'a'.repeat(400), 4);
assert.equal(report([open, longField, save, failure]).previous_actions[0].target.length, 240);
'''
        reporter = Path(__file__).resolve().parents[1] / 'arcgen/failure_reporter.cjs'
        outcome = subprocess.run(['node', '-e', script, str(reporter)],
                                 capture_output=True, text=True, timeout=15)
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
