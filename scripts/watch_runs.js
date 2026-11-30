// Call watchRuns({runId: label}) in a same-origin popup opened with window.open.
// Browser sign-in stays in Chrome. A script-opened tab can close after export.
async function watchRuns(labels) {
  if (location.origin !== 'https://arc-bench.com') throw new Error('Open ARC-Bench first');
  const ids = Object.keys(labels);
  if (!ids.length || ids.some(id => !/^[a-f0-9]{12}$/.test(id))) throw new Error('Invalid run ID');
  const output = document.createElement('pre');
  document.body.prepend(output);
  const results = new Map();
  const completed = new Set();
  const terminal = new Set(['PASSED', 'FAILED', 'ERROR', 'CANCELED', 'CANCELLED', 'TIMED_OUT', 'TIMEOUT', 'COMPLETED']);
  const interval = 5 * 60 * 1000;
  let timer;
  async function check(id) {
    if (completed.has(id)) return;
    try {
      const response = await fetch('/api/runs/' + id + '?include_step_logs=false&include_tests=false', {
        cache: 'no-store', signal: AbortSignal.timeout(45000)
      });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const run = await response.json();
      if (run.id !== id || typeof run.status !== 'string') throw new Error('Unexpected run response');
      results.set(id, {
        label: labels[id], id, file: run.original_filename, status: run.status, score: run.score,
        passed: run.passed_count, failed: run.failed_count, tokens: run.token_count,
        cost: run.token_cost_usd, currency: run.token_cost_currency, costComplete: run.cost_complete,
        checkedAt: new Date().toISOString()
      });
      if (terminal.has(run.status.toUpperCase())) completed.add(id);
    } catch (error) {
      results.set(id, {...results.get(id), id, label: labels[id], lastCheckError: String(error)});
    }
  }
  async function poll() {
    await Promise.all(ids.map(check));
    const rows = ids.map(id => results.get(id));
    output.textContent = JSON.stringify(rows, null, 2);
    document.title = rows.map(row => row.label + ' ' + (row.lastCheckError || row.status)).join(' | ');
    if (completed.size === ids.length) {
      const url = URL.createObjectURL(new Blob([output.textContent + '\n'], {type: 'application/json'}));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'arc-bench-' + ids.join('-') + '.json';
      link.textContent = 'Download run results';
      document.body.prepend(link);
      link.click();
      if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
        try { new Notification('ARC-Bench', {body: document.title}); } catch { /* optional */ }
      }
      setTimeout(() => { URL.revokeObjectURL(url); window.close(); }, 10000);
    } else {
      timer = setTimeout(poll, interval);
    }
    return rows;
  }
  window.addEventListener('pagehide', () => clearTimeout(timer), {once: true});
  return poll();
}
