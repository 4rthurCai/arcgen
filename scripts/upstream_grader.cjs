// Run the pinned upstream runner in Linux Chromium. Loopback keeps the same
// secure-context browser APIs available as a locally deployed app on the host.
const http = require('node:http');
const { spawn } = require('node:child_process');

const task = process.env.ARC_TASK;
const port = Number(process.env.APP_PORT);
if (!['sheet', 'github'].includes(task) || !Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error('Expected the task and the port of the isolated deployment');
}

const proxy = http.createServer((request, response) => {
  const upstream = http.request({
    hostname: 'host.docker.internal', port,
    path: request.url, method: request.method, headers: request.headers,
  }, incoming => {
    response.writeHead(incoming.statusCode, incoming.headers);
    incoming.on('error', () => response.destroy());
    incoming.pipe(response);
  });
  upstream.on('error', () => {
    if (!response.headersSent) response.writeHead(502);
    response.end();
  });
  request.on('aborted', () => upstream.destroy());
  request.pipe(upstream);
});

proxy.listen(0, '127.0.0.1', async () => {
  const origin = 'http://127.0.0.1:' + proxy.address().port;
  try {
    const health = await fetch(origin + '/api/health', { signal: AbortSignal.timeout(10000) });
    if (!health.ok) throw new Error('Could not reach the deployment from Chromium');
    await health.body.cancel();
    const runner = spawn(process.execPath, ['run-tests.cjs', 'arc-bench/' + task + '/tests', origin,
      '--reporter=json', '--output=/result/artifacts'], {
      stdio: 'inherit', env: { ...process.env, PLAYWRIGHT_JSON_OUTPUT_NAME: '/result/independent.json' },
    });
    process.on('SIGTERM', () => runner.kill('SIGTERM'));
    runner.once('error', error => console.error(error.message));
    runner.once('close', code => {
      process.exitCode = code ?? 2;
      proxy.close();
    });
  } catch (error) {
    console.error(error.message);
    process.exitCode = 2;
    proxy.close();
  }
});
