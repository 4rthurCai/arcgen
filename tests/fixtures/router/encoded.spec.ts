import { test, expect } from '../harness/acceptance_fixture.cjs';

test('Literal Unicode routes support client entry, encoded aliases, drafts and reload', async ({page}) => {
  await page.goto('/items/a');
  await page.getByLabel('Workspace').fill('Shared context');
  await page.getByRole('link', {name:'Open accented shelf',exact:true}).click();
  await expect(page.getByRole('heading', {name:'Accented shelf',exact:true})).toBeVisible();
  await expect(page.getByRole('heading', {name:'Leaf',exact:true})).toBeVisible();
  await expect(page.getByLabel('Workspace')).toHaveValue('Shared context');
  await page.getByLabel('Draft').fill('Retain this record draft');
  await page.getByRole('link', {name:'Encoded shelf alias',exact:true}).click();
  await expect(page.getByRole('status', {name:'View',exact:true})).toHaveText('?view=compact');
  await expect(page.getByLabel('Draft')).toHaveValue('Retain this record draft');
  await page.goBack();
  await expect(page.getByRole('status', {name:'View',exact:true})).toHaveText('default');
  await expect(page.getByLabel('Draft')).toHaveValue('Retain this record draft');
  await page.reload();
  await expect(page.getByRole('heading', {name:'Accented shelf',exact:true})).toBeVisible();
  await expect(page.getByRole('heading', {name:'Leaf',exact:true})).toBeVisible();
});

test('Static Unicode and percent literals accept equivalent browser segment encodings', async ({page}) => {
  for (const [path, name] of [
    ['/shelves/藏书/Leaf', 'Multibyte shelf'],
    ['/shelves/caf%c3%a9/Leaf', 'Accented shelf'],
    ['/shelves/counter/Leaf', 'Encoded static shelf'],
    ['/shelves/%63ounter/Leaf', 'Encoded static shelf'],
    ['/shelves/100%25/Leaf', 'Percent shelf'],
    ['/shelves/a%2fb/Leaf', 'Slash shelf'],
  ]) {
    await page.goto(path);
    await expect(page.getByRole('heading', {name,exact:true})).toBeVisible();
  }
});

test('Encoding comparison preserves separators, one decoding boundary and exact spelling', async ({page}) => {
  for (const [path, name] of [
    ['/shelves/a/b/Leaf', 'Page not found'],
    ['/shelves/a%252Fb/Leaf', 'Generic shelf'],
    ['/shelves/Caf%C3%A9/Leaf', 'Generic shelf'],
    ['/shelves/cafe%CC%81/Leaf', 'Generic shelf'],
    ['/shelves/%C3/Leaf', 'Page not found'],
    ['/verbatim/%C3/Leaf', 'Verbatim static spelling'],
  ]) {
    await page.goto('/items/a');
    // Client navigation keeps a malformed URL out of the HTTP server's decoder.
    await page.evaluate(path => { history.pushState({}, '', path); dispatchEvent(new PopStateEvent('popstate')); }, path);
    await expect(page.getByRole('heading', {name,exact:true})).toBeVisible();
  }
});

test('Equally specific routes retain literal spelling precedence and stable alias order', async ({page}) => {
  await page.goto('/items/a');
  for (const [link, name] of [
    ['Literal garden', 'Literal garden view'],
    ['Encoded garden', 'Encoded garden view'],
  ]) {
    await page.getByRole('link', {name:link,exact:true}).click();
    await expect(page.getByRole('heading', {name,exact:true})).toBeVisible();
    await page.reload();
    await expect(page.getByRole('heading', {name,exact:true})).toBeVisible();
  }
  for (const [path, name] of [
    ['/bays/caf%C3%A9/Leaf', 'Encoded bay'],
    ['/bays/caf%c3%a9/Leaf', 'Literal bay'],
    ['/gardens/g%61rden/Leaf', 'Encoded garden view'],
  ]) {
    await page.goto(path);
    await expect(page.getByRole('heading', {name,exact:true})).toBeVisible();
  }
});
