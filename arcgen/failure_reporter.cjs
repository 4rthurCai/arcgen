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
    // Assertions and fixture observations can separate a failed lookup from the
    // click or reload that put the browser there. Keep only completed interactions.
    const previous = [];
    const point = describe(failed);
    let setupLink;
    for (const {step, group} of calls) {
      const ended = step.startTime.getTime() + step.duration;
      if (step.category !== 'pw:api' || step.error || step.duration < 0 || ended > failed.step.startTime.getTime()) continue;
      const action = /^(Click|Tap|Fill|Check|Uncheck|Select|Navigate|Reload|Go back|Go forward)\b/i.exec(step.title);
      if (!action) continue;
      previous.push({ended, operation:action[1], target:String(step.params?.locator || '').slice(0, 240)});
      if (point.operation === 'toBeVisible' && /^(Click|Tap)$/i.test(action[1])
          && step.params?.locator === failed.step.params?.locator && /^getByRole\(['"]link['"],/.test(point.target)
          && /^\S+\s+Given\b/i.test(group) && /^\S+\s+Then\b/i.test(point.group)) {
        setupLink = group.split(/\s/, 1)[0];
      }
    }
    const trail = previous.sort((a, b) => a.ended - b.ended).slice(-2).map(({operation, target}) => ({operation, target}));
    result.attachments.push({name: 'failure-point', contentType: 'application/json',
      body: Buffer.from(JSON.stringify({failed_operation: point, previous_actions: trail,
        ...(setupLink ? {setup_link_step:setupLink} : {})}))});
  }
};
