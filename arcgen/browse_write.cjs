const {expect} = require('@playwright/test');

// Pause a single real reply at response headers. Do not read its body or replay the request.
async function holdResponse(page, origin, step, timeout) {
  const read = step.method === 'GET';
  if (read && !step.path) throw new Error('A held read response needs an exact application path.');
  const target = step.path ? new URL(step.path, origin) : null;
  if (target && target.origin !== origin) throw new Error('Expected a path on the generated application.');
  const client = await page.context().newCDPSession(page);
  let held, delivered = false, canceled = false, error;
  client.on('Fetch.requestPaused', event => {
    const url = new URL(event.request.url);
    if (!held && url.origin === origin && (!target || url.href === target.href)
        && event.request.method === step.method && event.networkId && event.responseStatusCode
        && !(event.responseStatusCode >= 300 && event.responseStatusCode < 400)) {
      held = {requestId:event.requestId, networkId:event.networkId, status:event.responseStatusCode};
      return;
    }
    // Unrelated reads can be aborted while paused or while this session
    // detaches. Only the selected network ID can establish its transfer.
    client.send('Fetch.continueRequest', {requestId:event.requestId}).catch(() => {});
  });
  client.on('Network.loadingFinished', event => {
    if (event.requestId === held?.networkId) delivered = true;
  });
  client.on('Network.loadingFailed', event => {
    if (event.requestId !== held?.networkId) return;
    if (read && event.canceled) canceled = true;
    else error = new Error(event.errorText);
  });
  await client.send('Network.enable');
  await client.send('Fetch.enable', {patterns:['XHR', 'Fetch'].map(resourceType => ({
    urlPattern:origin + '/*', resourceType, requestStage:'Response',
  }))});
  const observation = () => ({status:held.status, transfer:canceled ? 'canceled' : delivered ? 'finished' : 'held'});
  const wait = async () => {
    await expect.poll(() => Boolean(held || error), {timeout, message:'Waiting for an application response.'}).toBe(true);
    if (error) throw error;
    return observation();
  };
  return {
    wait,
    async release() {
      await wait();
      if (!canceled) {
        try { await client.send('Fetch.continueResponse', {requestId:held.requestId}); }
        catch (reason) {
          // An app can abort the request between the wait and this command.
          if (!read) throw reason;
          await expect.poll(() => canceled, {timeout, message:'Could not confirm cancellation of the held GET.'}).toBe(true);
        }
      }
      await expect.poll(() => Boolean(delivered || canceled || error),
        {timeout, message:'Waiting for the released response.'}).toBe(true);
      if (error) throw error;
      await client.detach();
      return observation();
    },
  };
}

module.exports = {holdResponse};
