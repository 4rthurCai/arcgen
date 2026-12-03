// Keep the actual mismatch in short Playwright diffs without unbounded call logs.
const MAX_LINES = 24;
const MAX_CHARS = 2400;

function excerpt(message) {
  const outside = /^\s*-\s+element is outside of the viewport\s*$/;
  let sawOutside = false;
  const lines = message.split('\n').filter(line => {
    if (!outside.test(line)) return true;
    if (sawOutside) return false;
    sawOutside = true;
    return true;
  });
  message = lines.join('\n');
  if (lines.length <= MAX_LINES && message.length <= MAX_CHARS) return message;
  const hint = sawOutside ? '\n  - element is outside of the viewport' : '';
  const marker = '\n... (error excerpt truncated)';
  const head = lines.slice(0, MAX_LINES - 1 - (hint ? 1 : 0)).join('\n')
    .slice(0, MAX_CHARS - marker.length - hint.length).replace(/[\uD800-\uDBFF]$/, '');
  return head + marker + (hint && !head.split('\n').some(line => outside.test(line)) ? hint : '');
}

module.exports = {excerpt};
