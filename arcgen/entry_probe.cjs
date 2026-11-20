// Read the declared first action on the home page as a new visitor, without clicking or signing in.
const {chromium} = require('@playwright/test');
const [url, targets, clock] = process.argv.slice(2);

async function run() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    if (clock) await page.clock.install({time: new Date(clock)});
    await page.goto(url, {waitUntil: 'domcontentloaded', timeout: 5000});
    const issues = await Promise.all(JSON.parse(targets).map(async ({scope, name, roles, source}) => {
      const owner = page.getByRole(scope[0], {name: scope[1], exact: true});
      const target = roles.map(role => owner.getByRole(role, {name, exact: true}))
        .reduce((a, b) => a.or(b)).filter({visible: true});
      try {
        await target.first().waitFor({timeout: 3000});
      } catch (error) {
        if (error.name !== 'TimeoutError') throw error;
      }
      const count = await target.count();
      if (count === 1) return;
      const snapshot = await owner.first().ariaSnapshot({timeout: 500}).catch(() => '(landmark absent)');
      return source + ': On / as a new visitor, ' + scope.join(' ') + ' needs one visible '
        + roles.join(' or ') + ' named exactly ' + JSON.stringify(name) + ', found ' + count
        + '. Use a link for navigation to a different page. Preserve other source-named entries. Observed: ' + snapshot.slice(0, 500);
    }));
    process.stdout.write(JSON.stringify(issues.filter(Boolean)));
  } finally {
    await browser.close();
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
