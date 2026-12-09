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

const inSection = (left, right) => `<section>${left}${right}</section>`;
const button = (name, attrs = '') => `<button ${attrs}>${name}</button>`;
const localCases = [
  {name:'local actual collision', html:inSection(link('Open'), button('Open')), counts:[1,1], hazard:'Open'},
  {name:'local distinct IDREF names', html:inSection('<span id="a">Account</span>' + link('Open','aria-labelledby="a"'),
    '<span id="b">Record</span>' + button('Open','aria-labelledby="b"')), counts:[0,0]},
  {name:'local aria labels override text', html:inSection(link('Open','aria-label="Account"'),
    button('Open','aria-label="Record"')), counts:[0,0]},
  {name:'local matching IDREF names', html:inSection('<span id="a">Open</span>' + link('More','aria-labelledby="a"'),
    '<span id="b">Open</span>' + button('Less','aria-labelledby="b"')), counts:[1,1], hazard:'Open'},
  {name:'local missing IDREF uses label', html:inSection(link('Icon','aria-labelledby="missing" aria-label="Open"'),
    button('Open')), counts:[1,1], hazard:'Open'},
  {name:'local non-target role', html:inSection(link('Open','role="menuitem"'), button('Open')), counts:[0,1]},
  {name:'local overridden button is link', html:inSection(button('Open','role="link"'), link('Open')), counts:[2,0]},
  {name:'local swapped native roles', html:inSection(button('Open','role="link"'), link('Open','role="button"')),
    counts:[1,1], hazard:'Open'},
  {name:'local display hidden', html:inSection(link('Open','style="display:none"'), button('Open')), counts:[0,1]},
  {name:'local visibility hidden', html:inSection(link('Open','style="visibility:hidden"'), button('Open')), counts:[0,1]},
  {name:'local aria-hidden ancestor', html:inSection('<div aria-hidden="true">' + link('Open') + '</div>', button('Open')),
    counts:[0,1]},
  {name:'local visible override', html:'<section style="visibility:hidden">' + link('Open','style="visibility:visible"') +
    button('Open','style="visibility:visible"') + '</section>', counts:[1,1], hazard:'Open'},
  {name:'local inert role matches', html:inSection('<div inert>' + link('Open') + '</div>', button('Open')),
    counts:[1,1], hazard:'Open'},
  {name:'local separate nearest scopes', html:inSection(link('Open'), '<section>' + button('Open') + '</section>'), counts:[1,1]},
  {name:'local document scope', html:link('Open') + button('Open'), counts:[1,1], hazard:'Open'},
  {name:'local case distinction', html:inSection(link('open'), button('Open')), counts:[0,1]},
  {name:'local name hint not authoritative', html:inSection('<span id="a" aria-label="Account">Open</span>' +
    link('Icon','aria-labelledby="a"'), '<span id="b" aria-label="Record">Open</span>' +
    button('Icon','aria-labelledby="b"')), counts:[0,0]},
];

const areaCases = [
  {name:'areas preserve case', html:'<section aria-label="Us">First</section><section aria-label="US">Second</section>',
    counts:{Us:1,US:1}},
  {name:'areas use referenced names', html:'<span id="a">North</span><span id="b">South</span>' +
    '<section aria-label="Unit" aria-labelledby="a">First</section><section aria-label="Unit" aria-labelledby="b">Second</section>',
    counts:{Unit:0,North:1,South:1}},
  {name:'areas ignore aria-hidden', html:'<section aria-label="Unit">First</section><div aria-hidden="true">' +
    '<section aria-label="Unit">Second</section></div>', counts:{Unit:1}},
  {name:'areas ignore CSS hidden', html:'<section aria-label="Unit">First</section>' +
    '<section aria-label="Unit" style="visibility:hidden">Second</section>', counts:{Unit:1}},
  {name:'areas confirm real duplicates', html:'<section aria-label="Unit">First</section><section aria-label="Unit">Second</section>',
    counts:{Unit:2}, hazard:'Unit'},
  {name:'areas confirm status duplicates', html:'<p role="status" aria-label="Count">1</p><p role="status" aria-label="Count">2</p>',
    role:'status', counts:{Count:2}, hazard:'Count'},
  {name:'areas retain nearest owner', html:'<section aria-label="North"><section aria-label="Unit">First</section></section>' +
    '<section aria-label="South"><section aria-label="Unit">Second</section></section>', counts:{Unit:2}},
  {name:'areas retain explicit roles', html:'<section role="status" aria-label="Unit">First</section>' +
    '<section aria-label="Unit">Second</section>', counts:{Unit:1}},
  {name:'area fragments use confirmed name', html:'<span id="a">Repeated</span><section aria-label="Document">' +
    '<section aria-label="Match abc" aria-labelledby="a">abc</section>' +
    '<section aria-label="Match abc" aria-labelledby="a">abc</section></section>',
    counts:{Repeated:2,'Match abc':0}, fragments:[['Match ','',false]], hazard:'Repeated'},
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
    for (const control of localCases) {
      const page = await browser.newPage();
      try {
        await page.setContent(control.html);
        const counts = await Promise.all(['link','button'].map(role => page.getByRole(role,{name:'Open',exact:true}).count()));
        assert.deepEqual(counts, control.counts, control.name + ' exact role oracle');
        const hazards = await sharedNames(page);
        assert.deepEqual(hazards, control.hazard ? [control.hazard] : [], control.name);
        evidence.push({name:control.name, counts, hazards});
      } finally { await page.close(); }
    }
    for (const control of areaCases) {
      const page = await browser.newPage();
      try {
        await page.setContent('<main>' + control.html + '</main>');
        for (const [name,count] of Object.entries(control.counts))
          assert.equal(await page.getByRole(control.role || 'region',{name,exact:true}).count(), count, control.name);
        const hazards = await sharedNames(page, {fragments:control.fragments || []});
        assert.deepEqual(hazards, control.hazard ? [control.hazard + ' (twice in one container)'] : [], control.name);
        evidence.push({name:control.name, hazards});
      } finally { await page.close(); }
    }
    const page = await browser.newPage();
    try {
      await page.setContent(pair(link('Archive'), link('Archive')) +
        '<section><a href="#open">Open</a><button>Open</button></section>');
      const unavailable = new Proxy(page, {get(target, key) {
        if (key === 'getByRole') return (role, options) => options.name === 'Archive'
          ? {evaluateAll:async () => {throw new Error('Observation interrupted');}}
          : target.getByRole(role, options);
        const value = target[key];
        return typeof value === 'function' ? value.bind(target) : value;
      }});
      assert.deepEqual(await sharedNames(unavailable), ['Open']);
      evidence.push({name:'one unavailable confirmation preserves other observations'});
      const localUnavailable = new Proxy(page, {get(target, key) {
        if (key === 'getByRole') return (role, options) => options.name === 'Open'
          ? {locator:() => {throw new Error('Local observation interrupted');}}
          : target.getByRole(role, options);
        const value = target[key];
        return typeof value === 'function' ? value.bind(target) : value;
      }});
      assert.deepEqual(await sharedNames(localUnavailable), ['Archive (header and page)']);
      evidence.push({name:'unavailable local confirmation preserves header evidence'});
      await page.setContent(pair(link('Archive'), link('Archive')) +
        '<section><a href="#open">Open</a><button>Open</button></section>' +
        '<section aria-label="Unit">First</section><section aria-label="Unit">Second</section>');
      const areaUnavailable = new Proxy(page, {get(target, key) {
        if (key === 'getByRole') return (role, options) => options.name === 'Unit'
          ? {evaluateAll:async () => {throw new Error('Area observation interrupted');}}
          : target.getByRole(role, options);
        const value = target[key];
        return typeof value === 'function' ? value.bind(target) : value;
      }});
      assert.deepEqual(await sharedNames(areaUnavailable), ['Open', 'Archive (header and page)']);
      evidence.push({name:'unavailable area confirmation preserves other evidence'});
    } finally { await page.close(); }
  } finally { await browser.close(); }
  process.stdout.write(JSON.stringify(evidence) + '\n');
})().catch(error => {console.error(error);process.exitCode = 1;});
