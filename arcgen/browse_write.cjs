const {expect} = require('@playwright/test');

// Pause in Chromium after the real server has replied. Never resend a mutation.
async function holdWrite(page, origin, step, timeout) {
  const target = step.path ? new URL(step.path, origin) : null;
  if (target && target.origin !== origin) throw new Error('Expected a path on the generated application.');
  const client = await page.context().newCDPSession(page);
  let held, delivered = false, error;
  client.on('Fetch.requestPaused', event => {
    const url = new URL(event.request.url);
    if (!held && url.origin === origin && (!target || url.href === target.href)
        && event.request.method === step.method && event.networkId && event.responseStatusCode
        && !(event.responseStatusCode >= 300 && event.responseStatusCode < 400)) {
      held = event;
      return;
    }
    client.send('Fetch.continueRequest', {requestId:event.requestId}).catch(reason => { error = reason; });
  });
  client.on('Network.loadingFinished', event => {
    if (event.requestId === held?.networkId) delivered = true;
  });
  client.on('Network.loadingFailed', event => {
    if (event.requestId === held?.networkId) error = new Error(event.errorText);
  });
  await client.send('Network.enable');
  await client.send('Fetch.enable', {patterns:['XHR', 'Fetch'].map(resourceType => ({
    urlPattern:origin + '/*', resourceType, requestStage:'Response',
  }))});
  const wait = async () => {
    await expect.poll(() => Boolean(held || error), {timeout, message:'Waiting for an application write response.'}).toBe(true);
    if (error) throw error;
  };
  return {
    wait,
    async release() {
      await wait();
      await client.send('Fetch.continueResponse', {requestId:held.requestId});
      await expect.poll(() => Boolean(delivered || error), {timeout, message:'Waiting for the released write response.'}).toBe(true);
      if (error) throw error;
      await client.detach();
    },
  };
}

module.exports = {holdWrite};
