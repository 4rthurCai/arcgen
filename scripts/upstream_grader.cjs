// Run the pinned upstream runner in Linux Chromium. Loopback keeps the same
// secure-context browser APIs available as a locally deployed app on the host.
const http = require('node:http');
const { spawn } = require('node:child_process');

const task = process.env.ARC_TASK;
const port = Number(process.env.APP_PORT);
if (!['sheet', 'github'].includes(task) || !Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error('Expected the task and the port of the isolated deployment');
}

let upstreamErrors = 0;
const proxy = http.createServer((request, response) => {
  const upstream = http.request({
    hostname: 'host.docker.internal', port,
    path: request.url, method: request.method, headers: request.headers,
  }, incoming => {
    response.writeHead(incoming.statusCode, incoming.headers);
    incoming.on('error', () => {
      if (!response.destroyed) upstreamErrors++;
      response.destroy();
    });
    incoming.pipe(response);
  });
  upstream.on('error', () => {
    if (!request.aborted) upstreamErrors++;
    if (!response.headersSent) response.writeHead(502);
    response.end();
  });
  request.on('aborted', () => upstream.destroy());
  request.pipe(upstream);
});

function closeProxy() {
  proxy.close();
  proxy.closeAllConnections();
}

async function checkBrowser(origin) {
  const {chromium} = require(require.resolve('@playwright/test', {paths: [process.cwd()]}));
  const browser = await chromium.launch();
  try {
    // This is a connectivity probe, not evidence for a scenario. Recording its
    // video can leave an ffmpeg child alive after the real suite has finished.
    // The unchanged upstream runner still records its normal failure artifacts.
    const context = await browser.newContext();
    try {
      const page = await context.newPage();
      const response = await page.goto(origin + '/api/health', {timeout: 10000});
      if (!response?.ok()) throw new Error('Chromium could not reach the deployment health endpoint');
    } finally {
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

proxy.listen(0, '127.0.0.1', async () => {
  const origin = 'http://127.0.0.1:' + proxy.address().port;
  try {
    await checkBrowser(origin);
    const runner = spawn(process.execPath, ['run-tests.cjs', 'arc-bench/' + task + '/tests', origin,
      '--reporter=json', '--output=/result/artifacts'], {
      stdio: 'inherit', env: { ...process.env, PLAYWRIGHT_JSON_OUTPUT_NAME: '/result/independent.json' },
    });
    process.on('SIGTERM', () => runner.kill('SIGTERM'));
    runner.once('error', error => console.error(error.message));
    runner.once('close', code => {
      if (upstreamErrors) console.error('Proxy upstream request errors:', upstreamErrors);
      process.exitCode = code ?? 2;
      closeProxy();
    });
  } catch (error) {
    console.error(error.message);
    process.exitCode = 2;
    closeProxy();
  }
});
