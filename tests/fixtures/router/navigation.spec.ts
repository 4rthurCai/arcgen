import { test, expect } from '../harness/acceptance_fixture.cjs';

test('A declared menu command preserves its role and follows its native or client destination', async ({page}) => {
  for (const [name, destination] of [['Native report', 'native'], ['Client report', 'client']]) {
    await page.goto('/items/a');
    const menu = page.getByRole('menu', {name:'Report shortcuts', exact:true});
    const command = menu.getByRole('menuitem', {name, exact:true});
    await expect(command).toBeVisible();
    await expect(menu.getByRole('link', {name, exact:true})).toHaveCount(0);
    await command.focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(new RegExp('/items/' + destination + '$'));
    await expect(page.getByRole('heading', {name:destination, exact:true})).toBeVisible();
  }
});

test('Dismiss only the topmost popup and preserve the dialog draft and focus', async ({page}) => {
  await page.goto('/items/a');
  const opener = page.getByRole('button', {name:'Edit stock filter'});
  const dialog = page.getByRole('dialog', {name:'Stock filter'});
  await opener.click();
  await dialog.getByLabel('Threshold').fill('700');
  await dialog.getByRole('button', {name:'Show hints'}).click();
  await expect(dialog.getByText('Available quantities')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog.getByText('Available quantities')).toBeHidden();
  await expect(dialog.getByLabel('Threshold')).toHaveValue('700');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();
  await opener.click();
  await expect(dialog.getByLabel('Threshold')).toHaveValue('2');
  const review = dialog.getByRole('button', {name:'Review changes'});
  await review.click();
  await page.getByRole('dialog', {name:'Confirmation'}).getByRole('button', {name:'Back to edits'}).click();
  await expect(page.getByRole('dialog', {name:'Confirmation'})).toHaveCount(0);
  await expect(review).toBeFocused();
  await dialog.getByRole('button', {name:'Discard filter'}).click();
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test('Controls remain reachable in a dialog taller than the viewport', async ({page}) => {
  await page.setViewportSize({width: 600, height: 320});
  await page.goto('/items/a');
  await page.evaluate(() => {
    const overlay = document.createElement('div');
    overlay.className = 'fixed inset-0';
    overlay.style.cssText = 'position:fixed;inset:0;background:white';
    overlay.innerHTML = '<section role="dialog" aria-label="Settings"><div style="height:850px"></div>'
      + '<button>Save changes</button></section>';
    overlay.querySelector('button')!.onclick = () => overlay.remove();
    document.body.append(overlay);
  });
  const dialog = page.getByRole('dialog', {name: 'Settings'});
  await dialog.getByRole('button', {name: 'Save changes'}).click();
  await expect(dialog).toHaveCount(0);
});

test('Initial redirect updates the address and the rendered destination', async ({page}) => {
  await page.goto('/start');
  await expect(page).toHaveURL(/\/items\/b$/);
  await expect(page.getByRole('heading', {name:'b', exact:true})).toBeVisible();
});

test('Record change isolates drafts and responses while retaining the workspace', async ({page}) => {
  await page.goto('/items/a');
  await page.getByLabel('Draft').fill('A only');
  await page.getByLabel('Workspace').fill('Shared');
  let release!: () => void;
  const deferred = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/preview/a', async route => {
    await deferred;
    await route.fulfill({body: 'Preview A'});
  });
  const request = page.waitForRequest('**/api/preview/a');
  await page.getByRole('button', {name:'Load preview'}).click();
  await request;
  await page.getByRole('link', {name:'Other record'}).click();
  await expect(page.getByRole('heading', {name:'b', exact:true})).toBeVisible();
  release();
  await expect(page.getByRole('status', {name:'Request'})).toHaveText('Done');
  await expect(page.getByRole('status', {name:'Preview'})).toBeEmpty();
  await expect(page.getByLabel('Draft')).toHaveValue('');
  await expect(page.getByLabel('Workspace')).toHaveValue('Shared');
});

test('Same record keeps its draft through query updates, aliases and browser history', async ({page}) => {
  await page.goto('/items/a');
  await page.getByLabel('Draft').fill('Keep me');
  const view = page.getByRole('status', {name:'View', exact:true});
  await page.getByRole('link', {name:'Compact view'}).click();
  await expect(view).toHaveText('?view=compact');
  await page.goBack();
  await expect(view).toHaveText('default');
  await page.goForward();
  await expect(view).toHaveText('?view=compact');
  await page.getByRole('link', {name:'Same record'}).click();
  await expect(page).toHaveURL(/\/items\/%61\/$/);
  await expect(page.getByLabel('Draft')).toHaveValue('Keep me');
});

test('A multi-step form keeps its draft on the same record', async ({page}) => {
  await page.goto('/forms/a/edit');
  const draft = page.getByLabel('Draft');
  await draft.fill('Step one');
  await page.getByRole('link', {name:'Review A'}).click();
  await expect(page.getByRole('status', {name:'View', exact:true})).toHaveText('review');
  await expect(draft).toHaveValue('Step one');
  await page.getByRole('link', {name:'Review B'}).click();
  await expect(page.getByRole('heading', {name:'b', exact:true})).toBeVisible();
  await expect(draft).toHaveValue('');
});

test('Static segments containing colons precede dynamic parameters', async ({page}) => {
  await page.goto('/period/UTC+05:30');
  await expect(page.getByRole('heading', {name:'Fixed period view',exact:true})).toBeVisible();
  await page.goto('/period/summer');
  await expect(page.getByRole('heading', {name:'Dynamic period',exact:true})).toBeVisible();
  await page.getByLabel('Workspace').fill('Keep workspace');
  await page.getByRole('link', {name:'Fixed period',exact:true}).click();
  await expect(page.getByRole('heading', {name:'Fixed period view',exact:true})).toBeVisible();
  await expect(page.getByLabel('Workspace')).toHaveValue('Keep workspace');
});
