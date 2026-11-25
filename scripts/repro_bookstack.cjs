// Assertions follow the original scenarios. Generation/repair never edits this local reproduction.
const {test, expect} = require('@playwright/test');
const fs = require('node:fs');
const input = JSON.parse(fs.readFileSync(process.env.ARC_REPRO_INPUT, 'utf8'));
const unique = prefix => `${prefix} r4-${Date.now()}-${Math.random().toString(16).slice(2, 7)}`;
const button = (root, name) => root.getByRole('button', {name, exact: true});
const entry = (root, name) => button(root, name).or(root.getByRole('link', {name, exact: true}));
test.beforeEach(async ({page}) => {
  if (input.clock) await page.clock.install({time: new Date(input.clock)});
  await page.goto(input.url);
});
test.afterEach(async ({page}, info) => {
  if (info.status !== info.expectedStatus) await info.attach('failure-aria', {
    body: await page.locator('body').ariaSnapshot({timeout:1500}).catch(()=>''), contentType:'text/plain'});
});
async function publish(page) {
  const book=unique(input.book), title=unique(input.page);
  await page.getByRole('link',{name:'Books',exact:true}).click();
  await button(page,'Create New Book').click();
  await page.getByRole('textbox',{name:'Name',exact:true}).fill(book);
  await page.getByRole('textbox',{name:'Description',exact:true}).fill('Created through the UI prerequisite.');
  await page.getByRole('textbox',{name:'Tags',exact:true}).fill('round4');
  await button(page,'Save Book').click();
  await expect(page.getByRole('heading',{name:book,exact:true})).toBeVisible();
  const parent=page.url();
  await button(page,'New Page').click();
  await page.getByRole('textbox',{name:'Page title',exact:true}).fill(title);
  await page.getByRole('textbox',{name:'Write your page content here...',exact:true}).fill(input.body);
  await button(page,'Save Page').click();
  await expect(page).toHaveURL(parent);
  const list=page.getByRole('region',{name:'Page list',exact:true});
  await expect(entry(list,title)).toHaveCount(1);
  await expect(entry(list,title)).toBeVisible();
  return {title,list};
}
test('SCN-REQ-2.2-01 login from homepage with Remember Me',async({page})=>{
  await page.getByRole('link',{name:'Login',exact:true}).click();
  await page.getByRole('textbox',{name:'Email',exact:true}).fill(input.account.email);
  await page.getByLabel('Password',{exact:true}).fill(input.account.password);
  await page.getByRole('checkbox',{name:'Remember Me',exact:true}).check();
  await button(page,'Login').click();
  await expect(page.getByText(input.account.nickname,{exact:true})).toBeVisible();
  await expect(page.getByRole('region',{name:'My Recent Drafts',exact:true})).toBeVisible();
});
test('SCN-REQ-6.1-01 anonymous publish from a UI-created book',async({page})=>{await publish(page);});
test('SCN-REQ-4.1-01 open a new shelf by its business name with the keyboard', async ({page}) => {
  test.skip(!input.shelf?.name || !input.shelf.description, 'The source supplies no named bootstrap shelf with a description.');
  const shelves = page.getByRole('link', {name:'Shelves', exact:true});
  const list = page.getByRole('region', {name:'Shelf list', exact:true});
  const name = unique(input.shelf.name);
  await shelves.click();
  await entry(list, input.shelf.name).click();
  await button(page, 'New Shelf').click();
  await page.getByRole('textbox', {name:'Name', exact:true}).fill(name);
  await page.getByRole('textbox', {name:'Description', exact:true}).fill(input.shelf.description);
  await button(page, 'Save Shelf').click();
  await expect(list).toBeVisible();
  await shelves.click();
  const created = entry(list, name);
  await expect(created).toHaveCount(1);
  await expect(created).toBeVisible();
  await created.focus();
  await expect(created).toBeFocused();
  await created.press('Enter');
  await expect(page.getByRole('heading', {name, exact:true})).toBeVisible();
});
test('SCN-REQ-6.4-01 read the exact published entry',async({page})=>{
  const {title,list}=await publish(page);await entry(list,title).click();
  await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible();
  await expect(page.getByText(input.body,{exact:true})).toBeVisible();
});
test('SCN-REQ-6.4-02 reopen the published editor',async({page})=>{
  const {title,list}=await publish(page);await entry(list,title).click();await button(page,'Edit').click();
  await expect(page.getByRole('textbox',{name:'Page title',exact:true})).toHaveValue(title);
  await expect(page.getByRole('textbox',{name:'Write your page content here...',exact:true})).toHaveValue(input.body);
  await expect(button(page,'Save Page')).toBeVisible();
});
