import {test, expect} from '../harness/acceptance_fixture.cjs';

test('Query-dependent reads run for URL changes, not for their own result or unrelated state', async ({page}) => {
  await page.goto('/query?tag=blue%20oak');
  const reads = page.getByRole('status', {name:'Query reads',exact:true});
  const tags = page.getByRole('status', {name:'Tags',exact:true});
  await expect(tags).toHaveText('blue oak');
  await expect(reads).toHaveText('1');
  await page.getByLabel('Query draft').fill('Keep my draft');
  await page.getByRole('button', {name:'Update unrelated state',exact:true}).click();
  await expect(page.getByRole('status', {name:'Renders',exact:true})).toHaveText('1');
  await expect(reads).toHaveText('1');
  await page.getByRole('link', {name:'Ordered tags',exact:true}).click();
  await expect(tags).toHaveText('maple / cedar');
  await expect(reads).toHaveText('2');
  await page.goBack();
  await expect(tags).toHaveText('blue oak');
  await expect(reads).toHaveText('3');
  await page.goForward();
  await expect(tags).toHaveText('maple / cedar');
  await expect(reads).toHaveText('4');
  await expect(page.getByLabel('Query draft')).toHaveValue('Keep my draft');
});

test('Same-document fragment links scroll and emit native events while keeping the mounted view', async ({page}) => {
  await page.goto('/query?tag=cedar');
  await page.getByLabel('Query draft').fill('Unsubmitted');
  await page.evaluate(() => {
    (window as any).hashEvents = [];
    window.addEventListener('hashchange', event => (window as any).hashEvents.push([event.oldURL, event.newURL]));
  });
  await page.getByRole('link', {name:'Jump to details',exact:true}).click();
  await expect(page).toHaveURL(/\/query\?tag=cedar#details$/);
  const target = page.getByRole('heading', {name:'Details target',exact:true});
  await expect(target).toBeInViewport();
  await expect.poll(() => page.evaluate(() => (window as any).hashEvents.length)).toBe(1);
  await page.goBack();
  await expect(page).toHaveURL(/\/query\?tag=cedar$/);
  await expect.poll(() => page.evaluate(() => (window as any).hashEvents.length)).toBe(2);
  await expect(page.getByLabel('Query draft')).toHaveValue('Unsubmitted');
  await expect(page.getByRole('status', {name:'Query reads',exact:true})).toHaveText('1');
  await page.getByRole('link', {name:'Jump to details',exact:true}).click();
  await expect(target).toBeInViewport();
  await page.getByRole('link', {name:'Top of page',exact:true}).click();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
  await expect.poll(() => page.evaluate(() => (window as any).hashEvents.length)).toBe(4);
});
