const {test: base, expect} = require('@playwright/test');
const test = base.extend({
  evidence: [async ({page}, use, info) => {
    const consoleErrors = [], apiErrors = [], pending = [];
    page.on('pageerror', e => consoleErrors.push(String(e)));
    page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text()); });
    page.on('requestfailed', r => apiErrors.push({url:r.url(), error:r.failure()?.errorText}));
    page.on('response', r => {
      if (r.status() >= 400) pending.push(r.text().catch(String).then(body =>
        apiErrors.push({url:r.url(), status:r.status(), body:body.slice(0,2000)})));
    });
    if (process.env.ARC_TEST_CLOCK) await page.clock.install({time:new Date(process.env.ARC_TEST_CLOCK)});
    await use();
    if (info.status !== 'passed') {
      await Promise.race([Promise.allSettled(pending), new Promise(r => setTimeout(r, 1000))]);
      const aria = await page.locator('body').ariaSnapshot({timeout:1500}).catch(String);
      await info.attach('failure-evidence', {contentType:'application/json', body:JSON.stringify({
        url:page.url(), aria:aria.slice(0,16000), consoleErrors:[...new Set(consoleErrors)], apiErrors})});
    }
  }, {auto:true, timeout:5000}]
});
module.exports = {test, expect};
