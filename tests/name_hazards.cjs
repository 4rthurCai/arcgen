const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require(path.join(process.env.ARC_TEST_HARNESS, 'node_modules/@playwright/test'));
const {sharedNames} = require('../arcgen/name_hazards.cjs');

const link = (name, attrs = '') => `<a href="#target" ${attrs}>${name}</a>`;
const pair = (first, second, attrs = '') => `<header ${attrs}>${first}</header><main>${second}</main>`;
const region = '<section aria-labelledby="title"><h2 id="title">Change plan</h2><button>Continue</button></section>';
const scoped = '<header><button>Continue</button></header><main>' + region + '</main>';
const cases = [
  {name:'actual duplicate', html:pair(link('Archive'), link('Archive')), counts:{Archive:2}, hazard:'Archive'},
  {name:'case-distinct', html:pair(link('Archive'), link('archive')), counts:{Archive:1, archive:1}},
  {name:'CSS-hidden', html:pair(link('Archive'), link('Archive'), 'style="visibility:hidden"'), counts:{Archive:1}},
  {name:'CSS-visible override', html:pair(link('Archive','style="visibility:visible"'), link('Archive'),
    'style="visibility:hidden"'), counts:{Archive:2}, hazard:'Archive'},
  {name:'aria-hidden', html:pair(link('Archive'), link('Archive'), 'aria-hidden="true"'), counts:{Archive:1}},
  {name:'inert remains matched', html:pair(link('Archive'), link('Archive'), 'inert'), counts:{Archive:2}, hazard:'Archive'},
  {name:'different IDREFs', html:pair('<span id="a">Account</span>' + link('More','aria-labelledby="a"'),
    '<span id="b">Record</span>' + link('More','aria-labelledby="b"')), counts:{Account:1, Record:1}},
  {name:'same IDREF name', html:pair('<span id="a">Shared</span>' + link('More','aria-labelledby="a"'),
    '<span id="b">Shared</span>' + link('Less','aria-labelledby="b"')), counts:{Shared:2}, hazard:'Shared'},
  {name:'IDREF image alt fallback', html:pair('<img id="a" alt="Archive">' + link('Archive','aria-labelledby="a"'),
    '<img id="b" alt="Archive">' + link('Archive','aria-labelledby="b"')), counts:{Archive:2}, hazard:'Archive'},
  {name:'invalid IDREF fallback', html:pair(link('Icon','aria-labelledby="missing" aria-label="Archive"'),
    link('Archive')), counts:{Archive:2}, hazard:'Archive'},
  {name:'IDREF overrides aria-label', html:pair('<span id="a">Account</span>' +
    link('More','aria-labelledby="a" aria-label="Shared"'), '<span id="b">Record</span>' +
    link('More','aria-labelledby="b" aria-label="Shared"')), counts:{Account:1, Record:1}},
  {name:'hint needs real role confirmation', html:pair('<span id="a" aria-label="Account">More</span>' +
    link('Icon','aria-labelledby="a"'), '<span id="b" aria-label="Record">More</span>' +
    link('Icon','aria-labelledby="b"')), counts:{Account:1, Record:1}},
  {name:'explicit link role', html:pair('<button role="link">Archive</button>', link('Archive')),
    counts:{Archive:2}, hazard:'Archive'},
  {name:'different explicit role', html:pair(link('Archive','role="menuitem"'), link('Archive')), counts:{Archive:1}},
  {name:'declared distinct scope', html:scoped, role:'button', counts:{Continue:2}, areas:[['region','Change plan']]},
  {name:'undeclared scope', html:scoped, role:'button', counts:{Continue:2}, hazard:'Continue'},
  {name:'extra third action', html:scoped + '<button>Continue</button>', role:'button', counts:{Continue:3},
    areas:[['region','Change plan']], hazard:'Continue'},
  {name:'nonunique declared scope', html:scoped + '<section aria-label="Change plan">Other</section>',
    role:'button', counts:{Continue:2}, areas:[['region','Change plan']], hazard:'Continue'},
];

(async () => {
  const browser = await chromium.launch({headless:true});
  const evidence = [];
  try {
    for (const control of cases) {
      const page = await browser.newPage();
      try {
        await page.setContent(control.html);
        for (const [name, count] of Object.entries(control.counts)) {
          const locator = page.getByRole(control.role || 'link', {name, exact:true});
          assert.equal(await locator.count(), count, control.name);
          if (count === 1) await locator.click({timeout:1000});
        }
        const hazards = await sharedNames(page, {areas:control.areas || []});
        const header = hazards.filter(name => name.endsWith(' (header and page)'));
        assert.deepEqual(header, control.hazard ? [control.hazard + ' (header and page)'] : [], control.name);
        if (control.name === 'declared distinct scope') {
          await page.getByRole('banner').getByRole('button',{name:'Continue',exact:true}).click();
          await page.getByRole('region',{name:'Change plan',exact:true}).getByRole('button',{name:'Continue',exact:true}).click();
        }
        evidence.push({name:control.name, header});
      } finally { await page.close(); }
    }
    const page = await browser.newPage();
    try {
      await page.setContent(pair(link('Archive'), link('Archive')) +
        '<section><a href="#open">Open</a><button>Open</button></section>');
      const unavailable = new Proxy(page, {get(target, key) {
        if (key === 'getByRole') return () => ({evaluateAll:async () => {throw new Error('Observation interrupted');}});
        const value = target[key];
        return typeof value === 'function' ? value.bind(target) : value;
      }});
      assert.deepEqual(await sharedNames(unavailable), ['Open']);
      evidence.push({name:'one unavailable confirmation preserves other observations'});
    } finally { await page.close(); }
  } finally { await browser.close(); }
  process.stdout.write(JSON.stringify(evidence) + '\n');
})().catch(error => {console.error(error);process.exitCode = 1;});
