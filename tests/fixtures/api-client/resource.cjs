// Neutral public read controls; the baseline preserves the old hook's state lifecycle.
const assert = require('node:assert/strict');
const http = require('node:http');
const path = require('node:path');
const esbuild = require('esbuild');
const {chromium, expect} = require(path.join(process.argv[2], 'node_modules/@playwright/test'));
const mode = process.argv[3];

const oldHook = `
function useRetainedLoad(url) {
  const [state, setState] = useState({data:null, error:null, status:0});
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    if (!url) return;
    let alive = true;
    api(url).then(result => {
      if (alive) setState({data:result.ok ? result.data : null,
        error:result.ok ? null : result.error ?? 'Request failed', status:result.status});
    });
    return () => { alive = false; };
  }, [url, nonce]);
  return {...state, reload:() => setNonce(value => value + 1)};
}`;
const baseline = mode === 'baseline';
const entry = `
import React, {useEffect, useLayoutEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {api} from './api';
import {Link} from './router';
${baseline ? oldHook : "import {useApiResource} from './resource';"}
window.readSignals = [];
window.observations = [];
const nativeFetch = window.fetch;
window.fetch = (url, options) => {
  if (!options?.method || options.method === 'GET') window.readSignals.push(options?.signal);
  return nativeFetch(url, ${['races', 'nav-relative'].includes(mode) ? '{...options, signal:undefined, cache:"no-store"}' : 'options'});
};
function Reader({url, identity}) {
  const state = ${baseline ? 'useRetainedLoad(url)' : mode === 'access'
    ? 'useApiResource(url, identity, "clear")' : 'useApiResource(url, identity)'};
  const [draft, setDraft] = useState('');
  useLayoutEffect(() => { window.observations.push({url, identity, pathname:window.location.pathname, data:state.data,
    loading:state.loading, error:state.error, status:state.status}); });
  return <section><output aria-label="Selected URL">{url ?? 'disabled'}</output>
    <output aria-label="Read data">{state.data?.label ?? ''}</output>
    <output aria-label="Data JSON">{JSON.stringify(state.data)}</output>
    <output aria-label="Read error">{state.error}</output>
    <output aria-label="Read status">{state.status}</output>
    <output aria-label="Loading">{String(state.loading)}</output>
    {state.data?.label && <a href={'/record/' + state.data.label}>Open saved entry</a>}
    <label>Local draft<input value={draft} onChange={e => setDraft(e.target.value)}/></label>
    <button onClick={state.reload}>Refresh</button>
  </section>;
}
function App() {
  const [url, setUrl] = useState(${JSON.stringify(['nav-relative', 'nav-base'].includes(mode) ? 'summary' : '/read?record=amber')}), [identity, setIdentity] = useState(1);
  const [mounted, setMounted] = useState(true), [extra, setExtra] = useState(0);
  const [write, setWrite] = useState('idle');
  return <main>
    {mounted && <Reader url={url} identity={identity}/>}
    <Link to="/workspace/Blue/overview">Blue workspace</Link>
    <Link to="/workspace/Amber/overview">Amber workspace</Link>
    <Link to="?view=details">Another view</Link>
    <Link to="#anchor">Same page anchor</Link>
    <button onClick={() => setUrl('http://[')}>Invalid URL</button>
    <button onClick={() => setUrl('/read?record=blue')}>Choose blue</button>
    <button onClick={() => setUrl('/read?record=amber')}>Choose amber</button>
    <button onClick={() => setUrl(null)}>Disable</button>
    <button onClick={() => setUrl('')}>Empty URL</button>
    <button onClick={() => setIdentity('1')}>Text identity</button>
    <button onClick={() => setMounted(false)}>Leave</button>
    <button onClick={() => setMounted(true)}>Return</button>
    <button onClick={() => setExtra(value => value + 1)}>Unrelated change</button>
    <output aria-label="Unrelated">{extra}</output>
    <button onClick={async () => setWrite(String((await api('/write', {method:'POST'})).status))}>Save peer</button>
    <button onClick={async () => setWrite(String((await api('/deny-write', {method:'POST'})).status))}>Rejected save</button>
    <output aria-label="Write status">{write}</output>
  </main>;
}
createRoot(document.getElementById('app')).render(${mode === 'strict' ? '<React.StrictMode><App/></React.StrictMode>' : '<App/>'});`;

(async () => {
  const bundle = (await esbuild.build({stdin:{contents:entry, resolveDir:__dirname, loader:'tsx'},
    bundle:true, write:false, jsx:'automatic',
    define:{'process.env.NODE_ENV':JSON.stringify(mode === 'strict' ? 'development' : 'production')}})).outputFiles[0].contents;
  const reads = [];
  let writes = 0;
  const server = http.createServer((request, response) => {
    if (request.method === 'GET' && request.headers['sec-fetch-dest'] === 'empty') {
      const read = {request, response, closed:false};
      response.on('close', () => { read.closed = true; });
      reads.push(read); return;
    }
    if (['/write', '/deny-write'].includes(request.url)) {
      writes++;
      response.writeHead(request.url === '/write' ? 200 : 403, {'Content-Type':'application/json'});
      return response.end('{}');
    }
    if (request.url === '/app.js') {
      response.setHeader('Content-Type', 'application/javascript'); return response.end(bundle);
    }
    response.setHeader('Content-Type', 'text/html');
    response.end('<!doctype html>' + (mode === 'nav-base' ? '<base href="/shared/">' : '')
      + '<div id="app"></div><script src="/app.js"></script>');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(3500);
    const errors = [];
    page.on('pageerror', error => errors.push(String(error)));
    await page.goto(`http://127.0.0.1:${server.address().port}${mode.startsWith('nav-') ? '/workspace/Amber/overview' : '/'}`);
    const field = name => page.getByRole('status', {name, exact:true});
    const click = name => page.getByRole('button', {name, exact:true}).click();
    const expectReads = count => expect.poll(() => reads.length).toBe(count);
    async function refresh() {
      const index = reads.length;
      await click('Refresh');
      await expectReads(index + 1);
      return index;
    }
    const frames = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    async function reply(index, value, status = 200) {
      const read = reads[index];
      assert.ok(read && !read.response.destroyed, 'response must still be deliverable');
      const received = page.waitForResponse(response => new URL(response.url()).pathname === new URL(read.request.url, 'http://local').pathname);
      read.response.writeHead(status, {'Content-Type':'application/json'});
      read.response.end(status === 204 ? undefined : JSON.stringify(value));
      await (await received).finished();
      await frames();
    }
    const data = field('Read data'), loading = field('Loading'), error = field('Read error');
    async function expectEmptyPending() {
      await expect(field('Data JSON')).toHaveText('null');
      await expect(loading).toHaveText('true');
      await expect(error).toBeEmpty();
      await expect(page.getByRole('link', {name:'Open saved entry', exact:true})).toHaveCount(0);
    }
    let result = {mode};
    if (mode === 'strict') {
      await expect.poll(() => page.evaluate(() => window.readSignals.length)).toBeGreaterThanOrEqual(2);
      await expect.poll(() => reads.filter(read => !read.closed).length).toBe(1);
      const signals = await page.evaluate(() => window.readSignals.map(signal => signal.aborted));
      assert.equal(signals[0], true);
      assert.equal(signals.at(-1), false);
      await reply(reads.length - 1, {label:'Strict current'});
      await expect(data).toHaveText('Strict current');
      await expect(loading).toHaveText('false');
    } else if (mode === 'unmount') {
      await expectReads(1);
      await click('Leave');
      await expect.poll(() => reads[0].closed).toBe(true);
      assert.equal(await page.evaluate(() => window.readSignals[0].aborted), true);
      await click('Return');
      await expectReads(2);
      await expectEmptyPending();
      await reply(1, {label:'Remounted'});
      await expect(data).toHaveText('Remounted');
      await click('Refresh');
      await expectReads(3);
      await click('Disable');
      await expect.poll(() => reads[2].closed).toBe(true);
      await expect(field('Data JSON')).toHaveText('null');
      await expect(loading).toHaveText('false');
      await expect(field('Read status')).toHaveText('0');
    } else if (mode === 'races') {
      // This transport deliberately ignores abort so the publication guard is tested independently.
      // no-store makes repeated-URL requests independently deliverable in this control.
      await expectReads(1);
      await click('Choose blue');
      await expectReads(2);
      await click('Choose amber');
      await expect.poll(() => page.evaluate(() => window.readSignals.length)).toBe(3);
      await expectReads(3);
      await reply(0, {label:'Obsolete amber'});
      await expectEmptyPending();
      await reply(1, {error:'Old denial'}, 403);
      await expectEmptyPending();
      await reply(2, {label:'Current amber'});
      await expect(data).toHaveText('Current amber');
      await expect(loading).toHaveText('false');
      await click('Refresh');
      await expectReads(4);
      await click('Refresh');
      await expectReads(5);
      await reply(4, {label:'Newer refresh'});
      await reply(3, {error:'Obsolete error'}, 500);
      await expect(data).toHaveText('Newer refresh');
      await expect(loading).toHaveText('false');
      await expect(error).toBeEmpty();
      assert.deepEqual(await page.evaluate(() => window.readSignals.map(signal => signal.aborted)),
        [true, true, true, true, false]);
    } else if (mode.startsWith('nav-')) {
      await expectReads(1);
      const initialTarget = mode === 'nav-relative' ? '/workspace/Amber/summary'
        : mode === 'nav-base' ? '/shared/summary' : '/read?record=amber';
      assert.equal(reads[0].request.url, initialTarget);
      await reply(0, {label:'Amber'});
      await expect(data).toHaveText('Amber');
      await page.getByLabel('Local draft').fill('Keep draft');
      const link = name => page.getByRole('link', {name, exact:true}).click();
      await link('Blue workspace');
      await expect(page).toHaveURL(/\/workspace\/Blue\/overview$/);
      if (mode === 'nav-relative') {
        await expectReads(2);
        assert.equal(reads[1].request.url, '/workspace/Blue/summary');
        await expectEmptyPending();
        const firstBlue = await page.evaluate(() => window.observations.find(row => row.pathname === '/workspace/Blue/overview'));
        assert.equal(firstBlue.data, null, 'persistent reader must hide old scope in its first route render');
        assert.equal(firstBlue.status, 0);
        await link('Amber workspace');
        await expectReads(3);
        assert.equal(reads[2].request.url, '/workspace/Amber/summary');
        await reply(1, {label:'Late blue'});
        await expectEmptyPending();
        await reply(2, {label:'Returned amber'});
        await expect(data).toHaveText('Returned amber');
        await page.goBack();
        await expectReads(4);
        assert.equal(reads[3].request.url, '/workspace/Blue/summary');
        await expectEmptyPending();
        await reply(3, {label:'Blue via history'});
        await expect(data).toHaveText('Blue via history');
        await page.goForward();
        await expectReads(5);
        await reply(4, {label:'Amber via history'});
        await expect(data).toHaveText('Amber via history');
        await link('Another view');
        await link('Same page anchor');
        await frames();
        assert.equal(reads.length, 5, 'query/hash changes do not change this relative request target');
      } else {
        await frames();
        assert.equal(reads.length, 1, 'fixed base and absolute paths do not refetch on unrelated navigation');
        await expect(data).toHaveText('Amber');
        await expect(loading).toHaveText('false');
        await click('Refresh');
        await expectReads(2);
        assert.equal(reads[1].request.url, initialTarget);
        await reply(1, {label:'Refreshed same scope'});
        await expect(data).toHaveText('Refreshed same scope');
      }
      await expect(page.getByLabel('Local draft')).toHaveValue('Keep draft');
      const count = reads.length;
      await click('Invalid URL');
      await expect(error).not.toBeEmpty();
      await expect(data).toBeEmpty();
      await expect(loading).toHaveText('false');
      assert.equal(reads.length, count, 'invalid URLs retain the ordinary transport-error state');
    } else {
      await expectReads(1);
      await reply(0, {label:'Amber'});
      await expect(data).toHaveText('Amber');
      if (baseline) {
        await click('Choose blue');
        await expectReads(2);
        await expect(field('Selected URL')).toHaveText('/read?record=blue');
        const pending = await data.innerText();
        assert.equal(pending, 'Amber', 'baseline exposes the old record before the next read settles');
        await click('Disable');
        await expect(field('Selected URL')).toHaveText('disabled');
        result = {pending, disabled:await data.innerText(), requests:reads.length};
      } else if (mode === 'scopes') {
        await page.getByLabel('Local draft', {exact:true}).fill('Preserve local work');
        await click('Choose blue');
        await expectReads(2);
        await expectEmptyPending();
        const firstBlue = await page.evaluate(() => window.observations.find(row => row.url === '/read?record=blue'));
        assert.equal(firstBlue.data, null, 'new scope must be empty in its first committed render');
        assert.equal(firstBlue.status, 0);
        await reply(1, {label:'Blue'});
        await expect(data).toHaveText('Blue');
        await click('Disable');
        await expect(field('Data JSON')).toHaveText('null');
        await expect(loading).toHaveText('false');
        await click('Refresh');
        await click('Save peer');
        await expect(field('Write status')).toHaveText('200');
        await frames();
        assert.equal(reads.length, 2, 'disabled reads must not fetch');
        await click('Choose blue');
        await expectReads(3);
        await expectEmptyPending();
        await reply(2, {label:'Returned blue'});
        await expect(data).toHaveText('Returned blue');
        await expect(page.getByLabel('Local draft', {exact:true})).toHaveValue('Preserve local work');
        await click('Text identity');
        await expectReads(4);
        await expectEmptyPending();
        const firstIdentity = await page.evaluate(() => window.observations.find(row => row.identity === '1'));
        assert.equal(firstIdentity.data, null, 'numeric and string identities must not collide');
        await reply(3, {label:'Other identity'});
        await expect(data).toHaveText('Other identity');
      } else if (mode === 'access') {
        const draft = page.getByLabel('Local draft');
        await draft.fill('unfinished');
        await page.evaluate(() => { window.observations.length = 0; });
        await click('Save peer');
        await expectReads(2);
        await expectEmptyPending();
        await expect(field('Read status')).toHaveText('0');
        const renders = await page.evaluate(() => window.observations.filter(row => row.loading));
        assert.ok(renders.length > 0 && renders.every(r => r.data === null && !r.status && !r.error));
        await reply(1, {error:'Access changed'}, 403);
        await expect(error).toHaveText('Access changed');
        await expect(field('Read status')).toHaveText('403');
        const index = await refresh();
        await expectEmptyPending();
        await expect(field('Read status')).toHaveText('0');
        await reply(index, {label:'Public'});
        await expect(data).toHaveText('Public');
        await expect(draft).toHaveValue('unfinished');
        assert.equal(reads.length, 3);
        assert.equal(writes, 1);
      } else if (mode === 'refresh') {
        await page.getByLabel('Local draft', {exact:true}).fill('Unsaved edit');
        await click('Unrelated change');
        await expect(field('Unrelated')).toHaveText('1');
        await frames();
        assert.equal(reads.length, 1);
        await click('Refresh');
        await expectReads(2);
        await expect(data).toHaveText('Amber');
        await expect(loading).toHaveText('true');
        await reply(1, {label:'Refreshed'});
        await expect(data).toHaveText('Refreshed');
        await click('Save peer');
        await expect(field('Write status')).toHaveText('200');
        await expectReads(3);
        await expect(data).toHaveText('Refreshed');
        await expect(loading).toHaveText('true');
        await reply(2, {label:'Peer change'});
        await expect(data).toHaveText('Peer change');
        await expect(loading).toHaveText('false');
        await click('Rejected save');
        await expect(field('Write status')).toHaveText('403');
        await frames();
        assert.equal(reads.length, 3, 'denied mutation must not schedule a read');
        assert.equal(writes, 2, 'each application action performs exactly one mutation');
        await expect(page.getByLabel('Local draft', {exact:true})).toHaveValue('Unsaved edit');
      } else if (mode === 'failures') {
        for (const status of [403, 404, 500]) {
          const index = await refresh();
          await reply(index, {error:'Refused ' + status}, status);
          await expect(field('Data JSON')).toHaveText('null');
          await expect(error).toHaveText('Refused ' + status);
          await expect(field('Read status')).toHaveText(String(status));
          await expect(loading).toHaveText('false');
          const recovery = await refresh();
          await expect(field('Data JSON')).toHaveText('null');
          await expect(loading).toHaveText('true');
          await reply(recovery, {label:'Recovered'});
          await expect(data).toHaveText('Recovered');
          await expect(error).toBeEmpty();
        }
        const read = reads[await refresh()];
        const headers = page.waitForResponse(response => response.url().includes('/read?'));
        read.response.writeHead(200, {'Content-Type':'application/json', 'Content-Length':'500'});
        read.response.write('{"label":');
        await headers;
        read.response.destroy();
        await expect(field('Data JSON')).toHaveText('null');
        await expect(loading).toHaveText('false');
        await expect(error).not.toBeEmpty();
        await expect(field('Read status')).toHaveText('0');
        await page.route('**/read?*', route => route.abort('internetdisconnected'));
        const failed = page.waitForEvent('requestfailed', request => request.url().includes('/read?'));
        await click('Refresh');
        await failed;
        await frames();
        await expect(loading).toHaveText('false');
        await expect(error).not.toBeEmpty();
        await expect(field('Data JSON')).toHaveText('null');
      } else if (mode === 'values') {
        for (const [status, value] of [[204, null], [200, null], [200, false], [200, 0], [200, '']]) {
          await reply(await refresh(), value, status);
          await expect(field('Data JSON')).toHaveText(JSON.stringify(value));
          await expect(field('Read status')).toHaveText(String(status));
          await expect(loading).toHaveText('false');
          await expect(error).toBeEmpty();
        }
        const index = reads.length;
        await click('Empty URL');
        await expectReads(index + 1);
        await expectEmptyPending();
        await reply(index, {label:'Root resource'});
        await expect(data).toHaveText('Root resource');
        assert.equal(reads.at(-1).request.url, '/');
      } else throw new Error('Unknown control ' + mode);
    }
    assert.deepEqual(errors, []);
    console.log(JSON.stringify(result));
  } finally {
    await browser.close();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
