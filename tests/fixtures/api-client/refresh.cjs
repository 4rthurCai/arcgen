// Real React subscribers and HTTP body failures around the unmodified shared API client.
const assert = require('node:assert/strict');
const http = require('node:http');
const path = require('node:path');
const esbuild = require('esbuild');
const {chromium, expect} = require(path.join(process.argv[2], 'node_modules/@playwright/test'));

const entry = `
import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {api, useDataVersion} from './api';
function Summary() {
  const version = useDataVersion(), [count, setCount] = useState(null);
  useEffect(() => {
    let live = true;
    api('GET', '/count').then(result => { if (live) setCount(result.data.count); });
    return () => { live = false; };
  }, [version]);
  return <header><output aria-label="Version">{version}</output><output aria-label="Count">{count}</output></header>;
}
function Editor({setStatus, leave}) {
  const pending = useRef(null), version = useDataVersion();
  // Cleanup both on leaving and on refresh: notifying before body settlement would cancel a healthy reply.
  useEffect(() => () => pending.current?.abort(), [version]);
  return <section><button onClick={async () => {
    pending.current = new AbortController();
    setStatus('saving');
    try {
      const result = await api('/write', {method:'POST', signal:pending.current.signal});
      setStatus(result.status === 202 ? 'accepted' : result.ok ? 'saved' : 'rejected');
    } catch { setStatus('interrupted'); }
  }}>Save</button><button onClick={leave}>Leave editor</button></section>;
}
function App() {
  const [status, setStatus] = useState('ready'), [editor, setEditor] = useState(true);
  return <><Summary/><output aria-label="Request">{status}</output>
    {editor ? <Editor setStatus={setStatus} leave={() => setEditor(false)}/> : <p>Directory</p>}</>;
}
createRoot(document.getElementById('app')).render(<App/>);`;

async function run(browser, bundle, mode) {
  let actual = 0, reads = 0, writes = 0, writer;
  let sawWrite;
  const received = new Promise(resolve => { sawWrite = resolve; });
  const server = http.createServer((request, response) => {
    if (request.url === '/count') {
      reads++;
      response.setHeader('Content-Type', 'application/json');
      return response.end(JSON.stringify({count: actual}));
    }
    if (request.url === '/write') {
      writes++;
      sawWrite();
      if (mode === 'before-headers') return;
      const status = mode === 'denied-body' ? 409 : typeof mode === 'number' ? mode : 200;
      if (status === 200 || status === 204) actual++;
      response.writeHead(status, {'Content-Type': 'application/json'});
      if (typeof mode === 'number') {
        return response.end([204, 304].includes(status) ? undefined : JSON.stringify({count: actual}));
      }
      response.write('{"count":');
      writer = response;
      return;
    }
    if (request.url === '/app.js') {
      response.setHeader('Content-Type', 'application/javascript');
      return response.end(bundle);
    }
    response.setHeader('Content-Type', 'text/html');
    response.end('<!doctype html><title>Records</title><div id="app"></div><script src="/app.js"></script>');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const context = await browser.newContext();
  const page = await context.newPage();
  page.setDefaultTimeout(3500);
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  try {
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    const count = page.getByRole('status', {name:'Count', exact:true});
    const version = page.getByRole('status', {name:'Version', exact:true});
    const status = page.getByRole('status', {name:'Request', exact:true});
    await expect(count).toHaveText('0');
    await expect(version).toHaveText('0');
    let observed = null;
    if (mode === 'before-headers') {
      await page.getByRole('button', {name:'Save', exact:true}).click();
      await Promise.race([received, new Promise((_, reject) => {
        const timeout = setTimeout(() => reject(new Error('server did not receive the write')), 3500);
        timeout.unref();
      })]);
      await page.getByRole('button', {name:'Leave editor', exact:true}).click();
    } else {
      const acknowledged = page.waitForResponse(response => response.url().endsWith('/write'));
      await page.getByRole('button', {name:'Save', exact:true}).click();
      observed = (await acknowledged).status();
      if (typeof mode !== 'number') {
        await expect(version).toHaveText('0', {timeout:3500});
        if (mode === 'abort-body') await page.getByRole('button', {name:'Leave editor', exact:true}).click();
        else writer.destroy();
      }
    }
    const refreshed = [200, 202, 204, 'abort-body', 'break-body'].includes(mode);
    const expectedStatus = typeof mode === 'number' ?
      mode === 202 ? 'accepted' : mode < 300 ? 'saved' : 'rejected' : 'interrupted';
    await expect(status).toHaveText(expectedStatus);
    await expect(version).toHaveText(refreshed ? '1' : '0');
    await expect(count).toHaveText(String(actual));
    assert.equal(writes, 1, 'the shared client must not retry a write');
    await expect.poll(() => reads).toBe(refreshed ? 2 : 1);
    assert.deepEqual(errors, []);
    return {mode, response:observed, actual, reads, writes, status:await status.innerText()};
  } finally {
    await context.close();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
}

(async () => {
  const bundle = (await esbuild.build({stdin:{contents:entry, resolveDir:__dirname, loader:'tsx'},
    bundle:true, write:false, jsx:'automatic', define:{'process.env.NODE_ENV':'"production"'}})).outputFiles[0].contents;
  const browser = await chromium.launch({headless:true});
  try {
    const results = [];
    for (const mode of [200, 202, 204, 304, 409, 'before-headers', 'abort-body', 'break-body', 'denied-body']) {
      results.push(await run(browser, bundle, mode));
    }
    console.log(JSON.stringify(results));
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
