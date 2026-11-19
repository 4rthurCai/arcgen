// The JSON reporter keeps test.step groups. Preserve the browser operation inside a failed group as well.
function browserSteps(steps, group, output) {
  for (const step of steps) {
    if (step.category === 'test.step') {
      browserSteps(step.steps, step.title, output);
    } else if (step.category === 'pw:api' || step.category === 'expect') {
      output.push({step, group});
      browserSteps(step.steps, group, output);
    } else if (step.category !== 'fixture') {
      browserSteps(step.steps, group, output);
    }
  }
}

function describe({step, group}) {
  // A fill or press title can include the input. Keep only the operation and target, never its arguments.
  const operation = step.category === 'expect'
    ? step.title.match(/\bto[A-Z]\w*/)?.[0] || 'expect'
    : step.title.split(/\s/)[0];
  return {operation, target: String(step.params?.locator || '').slice(0, 240), group: (group || '').slice(0, 180)};
}

module.exports = class FailureReporter {
  onTestEnd(test, result) {
    if (!['failed', 'timedOut'].includes(result.status)) return;
    const calls = [];
    browserSteps(result.steps, '', calls);
    // A caught failure in an earlier helper is not the failed test operation. Match the terminal error.
    const messages = new Set(result.errors.map(error => error.message).filter(Boolean));
    let failed = calls.findLast(call => messages.has(call.step.error?.message));
    if (!failed && result.status === 'timedOut')
      failed = calls.findLast(call => call.step.duration < 0 || /test timeout|test ended/i.test(call.step.error?.message || ''));
    if (!failed) return;
    result.attachments.push({name: 'failure-point', contentType: 'application/json',
      body: Buffer.from(JSON.stringify({failed_operation: describe(failed)}))});
  }
};
