// Fixed original-scenario assertions; generated code and model repairs cannot edit these tests.
const {test, expect} = require('@playwright/test');
const input = JSON.parse(require('node:fs').readFileSync(process.env.ARC_REPRO_INPUT, 'utf8'));
const button = (root, name) => root.getByRole('button', {name, exact: true});
const note = (page, title) => page.getByRole('region', {name: title, exact: true});
const unique = title => `${title} ${Date.now().toString(16)}-${Math.random().toString(16).slice(2, 8)}`; // no 'st'
test.beforeEach(async ({page}) => { await page.goto(input.url); });
test.afterEach(async ({page}, info) => {
  if (info.status !== info.expectedStatus) await info.attach('failure-aria', {
    body: await page.locator('body').ariaSnapshot({timeout: 1500}).catch(() => ''), contentType: 'text/plain'});
});
async function expectNote(page, title, content) {
  await expect(note(page, title)).toHaveCount(1);
  await expect(note(page, title)).toBeVisible();
  for (const line of content.split('\n')) await expect(note(page, title)).toContainText(line);
}
async function create(page, [base, content]) {
  const title = unique(base);
  await button(page, 'Take a note').click();
  const editor = page.getByRole('dialog', {name: 'Note editor', exact: true});
  await editor.getByRole('textbox', {name: 'Title', exact: true}).fill(title);
  await editor.getByRole('textbox', {name: 'Content', exact: true}).fill(content);
  await button(editor, 'Close').click();
  await expect(editor).toBeHidden();
  await expectNote(page, title, content);
  return title;
}
const sidebar = page => page.getByRole('navigation', {name: 'Sidebar', exact: true});
test('REQ-2.2 create via Take a note and retain after reload', async ({page}) => {
  const title = await create(page, input.create);
  await page.reload();
  await expectNote(page, title, input.create[1]);
});
test('REQ-2.4 delete then Undo inside the named status', async ({page}) => {
  const title = await create(page, input.delete), card = note(page, title);
  await card.hover(); await button(card, `More options ${title}`).click();
  await card.getByRole('menuitem', {name: 'Delete Note', exact: true}).click();
  await expect(card).toHaveCount(0);
  const status = page.getByRole('status', {name: 'Note deleted', exact: true});
  await button(status, 'Undo').click();
  await expect(page.getByRole('status', {name: 'Action undone', exact: true})).toBeVisible();
  await expectNote(page, title, input.delete[1]);
  await button(sidebar(page), 'Trash').click();
  await expect(note(page, title)).toHaveCount(0);
});
test('REQ-2.6 archive then Undo inside the named status', async ({page}) => {
  const title = await create(page, input.archive), card = note(page, title);
  await card.hover(); await button(card, `Archive ${title}`).click();
  await expect(card).toHaveCount(0);
  await button(page.getByRole('status', {name: 'Note archived', exact: true}), 'Undo').click();
  await expect(page.getByRole('status', {name: 'Action undone', exact: true})).toBeVisible();
  await expectNote(page, title, input.archive[1]);
  await button(sidebar(page), 'Archived').click();
  await expect(note(page, title)).toHaveCount(0);
});
test('REQ-4.1 search st in title/content and clear', async ({page}) => {
  const titles = [];
  for (const value of input.search) titles.push(await create(page, value));
  const search = page.getByRole('searchbox', {name: 'Search', exact: true});
  await search.fill('st');
  for (const title of titles.slice(0, 2)) {
    const marks = note(page, title).getByRole('region', {name: 'Highlight st', exact: true});
    await expect(marks.first()).toBeVisible();
    for (const mark of await marks.all()) await expect(mark).toHaveText(/^st$/i);
  }
  await expect(note(page, titles[2])).toHaveCount(0);
  await search.fill(''); await button(sidebar(page), 'Notes').click();
  for (let i = 0; i < titles.length; i++) await expectNote(page, titles[i], input.search[i][1]);
});
test('REQ-5.2 grid/list switches preserve notes and real geometry', async ({page}) => {
  const titles = [];
  for (const value of input.view) titles.push(await create(page, value));
  const region = page.getByRole('region', {name: 'Notes', exact: true});
  await expect(region).toHaveAccessibleDescription(/Grid view/);
  await button(page, 'List view').click();
  await expect(region).toHaveAccessibleDescription(/List view/);
  const boxes = await Promise.all(titles.map(title => note(page, title).boundingBox()));
  expect(boxes.every(Boolean)).toBeTruthy();
  expect(Math.max(...boxes.map(b => b.x)) - Math.min(...boxes.map(b => b.x))).toBeLessThan(2);
  const ordered = boxes.sort((a, b) => a.y - b.y);
  expect(ordered.every((b, i) => i === 0 || b.y >= ordered[i - 1].y + ordered[i - 1].height - 1)).toBeTruthy();
  await button(page, 'Grid view').click();
  await expect(region).toHaveAccessibleDescription(/Grid view/);
  const grid = await Promise.all(titles.map(title => note(page, title).boundingBox()));
  expect(Math.max(...grid.map(b => b.x)) - Math.min(...grid.map(b => b.x))).toBeGreaterThan(10);
  await expect(button(page, 'List view')).toBeVisible();
  for (let i = 0; i < titles.length; i++) await expectNote(page, titles[i], input.view[i][1]);
});
